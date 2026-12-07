//! Acquires and recovers fenced native execution before releasing its result.

use tokio::time::Instant;

use super::wire::{ResultEvent, lineage_event};
use super::{
    Delivery, DeliveryOutcome, VerifiedNativeWork, WorkerService,
    WorkerServiceError,
};
use crate::StagingAdmission;
use crate::admission::AdmittedCommand;
use crate::authorization::AuthorizationPort;
use crate::gol::{
    AdmittedGolCommand, CommandAdmission, GolError, GolExecutionContract,
    GolTransferScope,
};
use crate::ledger::{
    Claim, ExecutionCommand, ExecutionLease, ExecutionLedger, LedgerError,
    NativeRecoveryCandidate, PreparedNativeRecovery, ResultWire,
};
use crate::ports::{Clock, CommandPublisher, ScientificRuntime};

impl<
    L: ExecutionLedger,
    R: ScientificRuntime,
    P: CommandPublisher,
    A: AuthorizationPort,
    C: Clock,
> WorkerService<L, R, P, A, C>
{
    pub(super) async fn handle_verified_native(
        &self,
        execution: &ExecutionCommand,
        native: VerifiedNativeWork<'_>,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let lease = match self.ledger.claim_execution(execution).await? {
            Claim::InProgress => return Err(WorkerServiceError::InProgress),
            Claim::Completed(result) => {
                return self
                    .replay_completed(
                        native.admitted,
                        native.transfer,
                        native.request.command,
                        result,
                    )
                    .await;
            },
            Claim::Failed(failure) => {
                let admission = self
                    .resume_native(native.transfer, &native.admitted)
                    .await?;
                let delivery = Delivery {
                    admitted: native.admitted,
                    gol: admission,
                };
                let attempt = u32::try_from(failure.attempt())
                    .map_err(|_| WorkerServiceError::InvalidRetry)?;
                self.replay_failure(&delivery, failure, attempt).await?;
                return Ok(DeliveryOutcome::FailurePublished);
            },
            Claim::Acquired(lease) => lease,
        };

        match self
            .ledger
            .prepared_native_recovery(&lease, &native.scope)
            .await?
        {
            NativeRecoveryCandidate::Authorized(candidate) => {
                let result = ResultEvent::replay(
                    &native.admitted,
                    candidate.wire().decode()?,
                )?;
                let output = native
                    .binding
                    .execute(native.admitted.command().payload())
                    .await?;
                let expected = result
                    .body()
                    .get("output")
                    .ok_or(WorkerServiceError::InvalidResult)?;
                if serde_json::to_vec(expected)
                    .map_err(|_| WorkerServiceError::InvalidResult)? !=
                    serde_json::to_vec(&output)
                        .map_err(|_| WorkerServiceError::InvalidResult)?
                {
                    return Err(WorkerServiceError::InvalidResult);
                }
                self.release_native_candidate(
                    native, lease, candidate, result,
                )
                .await?;
                Ok(DeliveryOutcome::Replayed)
            },
            NativeRecoveryCandidate::Legacy { input_bound } => {
                self.finish_legacy_native(native, lease, input_bound).await
            },
            NativeRecoveryCandidate::Missing => {
                self.execute_native_first(native, lease).await
            },
        }
    }

    async fn resume_native(
        &self,
        scope: GolTransferScope,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<AdmittedGolCommand, WorkerServiceError> {
        let command = admitted.command();
        let proof = command.lineage().ok_or(GolError::Denied)?;
        Ok(self
            .gate
            .authorize_before_claim(
                scope,
                CommandAdmission::Lineage {
                    proof,
                    command_id: command.event_id(),
                },
            )
            .await?)
    }

    async fn finish_legacy_native(
        &self,
        native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
        input_bound: bool,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let gol = self
            .resume_native(native.transfer, &native.admitted)
            .await?;
        let evidence = native.scope.bind_admission(gol.admission())?;
        let wire = if input_bound {
            self.ledger
                .prepared_native_completion(&lease, &evidence)
                .await?
                .filter(|candidate| candidate.same_admission())
                .map(|candidate| candidate.into_wire())
        } else {
            self.ledger
                .prepared_completion(
                    &lease,
                    &StagingAdmission::parse(gol.admission())
                        .map_err(|_| LedgerError::InvalidCommand)?,
                )
                .await?
        }
        .ok_or(LedgerError::ScopeConflict)?;
        let result = ResultEvent::replay(&native.admitted, wire.decode()?)?;
        let successors = result.successors(&native.admitted)?;
        let checkpoint = self
            .gate
            .issue_checkpoint(&gol, native.request.command, wire.digest())
            .await?;
        if input_bound {
            self.ledger
                .complete_native(lease, &wire, &checkpoint, &evidence)
                .await?;
        } else {
            self.ledger.complete(lease, &wire, &checkpoint).await?;
        }
        let delivery = Delivery {
            admitted: native.admitted,
            gol,
        };
        self.publish_result(&delivery, result, successors).await?;
        Ok(DeliveryOutcome::Replayed)
    }

    async fn execute_native_first(
        &self,
        mut native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let gol = self
            .resume_native(native.transfer, &native.admitted)
            .await?;
        let contract = GolExecutionContract::from_parameters(
            native.admitted.step().parameters(),
        )?;
        self.gate.authorize_execution(&gol, &contract).await?;
        self.ledger.renew(&lease).await?;
        let command = native.admitted.command();
        let event = lineage_event(command, "running", command.attempt(), None);
        let publication =
            self.gate.publish_native_running(&gol, native.request, || {
                self.publisher.publish(command.identity(), event)
            });
        let authorization = self.while_leased(&lease, publication).await??;
        let started = Instant::now();
        let output = native.binding.execute(command.payload()).await?;
        let result =
            ResultEvent::completed(command, started.elapsed(), output)?;
        let candidate = PreparedNativeRecovery {
            wire: ResultWire::new(result.body())?,
            authorization,
        };
        let evidence = native.scope.bind_admission(gol.admission())?;
        self.ledger
            .stage_native_recovery(&lease, &candidate, &evidence)
            .await?;
        native.transfer = gol.into_scope();
        self.release_native_candidate(native, lease, candidate, result)
            .await?;
        Ok(DeliveryOutcome::Completed)
    }

    async fn release_native_candidate(
        &self,
        native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
        candidate: PreparedNativeRecovery,
        result: ResultEvent,
    ) -> Result<(), WorkerServiceError> {
        let successors = result.successors(&native.admitted)?;
        let hash = candidate.wire().digest();
        let checkpoint = self
            .gate
            .seal_native(
                &native.transfer,
                native.request,
                hash,
                candidate.authorization(),
            )
            .await?;
        self.ledger
            .complete_native_recovery(
                lease,
                &candidate,
                &checkpoint,
                &native.scope,
            )
            .await?;
        let gol = self
            .gate
            .restore_checkpoint(
                native.transfer,
                native.request.command,
                hash,
                checkpoint.as_str(),
            )
            .await?;
        let delivery = Delivery {
            admitted: native.admitted,
            gol,
        };
        self.publish_result(&delivery, result, successors).await
    }
}
