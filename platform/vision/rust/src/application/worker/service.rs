//! Owns the admitted inference command lifecycle across Gateway, ledger and
//! runtime.

use std::future::Future;
use std::time::Duration;

use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use serde_json::{Map, Value};
use thiserror::Error;
use tokio::time::{Instant, sleep};
use vision_orchestration::model::{Affinity, ModelError};
use vision_orchestration::runtime::WorkerInvocation;
#[cfg(test)]
use {
    crate::publication::PublicationId, uuid::Uuid,
    vision_orchestration::model::RuntimeName,
};

use crate::StagingAdmission;
use crate::admission::{
    AdmissionError, AdmittedCommand, PipelineCommand, admit_command,
};
use crate::authorization::AuthorizationPort;
use crate::command_input::CommandInputDigest;
use crate::execution_output::ExecutionOutput;
use crate::gol::{
    AdmittedGolCommand, CheckpointCommand, CommandAdmission, GolError,
    GolExecutionContract, GolPublicationGate, GolPublishError,
    GolTransferScope, NativeRecoveryRequest,
};
use crate::ingress::DispatchError;
use crate::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionDiagnostic,
    ExecutionLease, ExecutionLedger, FailureDisposition, LeaseDuration,
    LedgerError, ResultWire, VerifiedNativeRecovery,
};
use crate::ports::Clock;
pub use crate::ports::{
    BrokerFailure, CommandPublisher, RuntimeDispatchError, ScientificRuntime,
    WorkerDestination, WorkerPublication,
};
use crate::publication::{
    Publication, PublicationCatalog, ResourceClass, StepKind, StepRoute,
};

mod native;
mod native_recovery;
pub use native::NativeBinding;

mod extensions;
use extensions::{
    CausalStatus, hipporag2_projection, validate_causal_receipt,
};

mod slm;

mod regex;

mod wire;
use wire::{ResultEvent, ScientificOutcome, command_payload, lineage_event};

mod binding;
pub use binding::ScientificBinding;
use binding::{JournaledStep, ScientificStep};

mod publication;

/// Operator-selected execution limited to an exact published step.
#[derive(Clone, Copy)]
pub enum WorkerBinding<'a> {
    /// An admitted runtime and allocation for a scientific step.
    Scientific(&'a ScientificBinding),
    /// A compiled native step requiring no scientific runtime.
    Native(&'a NativeBinding),
}

impl<'a> From<&'a ScientificBinding> for WorkerBinding<'a> {
    fn from(binding: &'a ScientificBinding) -> Self {
        Self::Scientific(binding)
    }
}

impl<'a> From<&'a NativeBinding> for WorkerBinding<'a> {
    fn from(binding: &'a NativeBinding) -> Self {
        Self::Native(binding)
    }
}

impl<'a> WorkerBinding<'a> {
    fn select(
        self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<Work<'a>, WorkerServiceError> {
        match self {
            Self::Scientific(binding) => Ok(Work::Scientific {
                affinity: binding.affinity(admitted)?,
                binding,
            }),
            Self::Native(binding) => {
                binding.check(admitted)?;
                Ok(Work::Native(binding))
            },
        }
    }
}

enum Work<'a> {
    Scientific {
        binding: &'a ScientificBinding,
        affinity: Affinity,
    },
    Native(&'a NativeBinding),
}

struct VerifiedNativeWork<'a> {
    admitted: AdmittedCommand<'a>,
    transfer: GolTransferScope,
    binding: &'a NativeBinding,
    request: NativeRecoveryRequest<'a>,
    scope: VerifiedNativeRecovery,
}

impl Work<'_> {
    fn is_fenced(&self) -> bool {
        matches!(self, Self::Scientific { binding, .. } if binding.is_fenced())
    }
}

/// The broker may acknowledge a command only after its publications settle.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DeliveryOutcome {
    /// A newly computed result and its associated publications completed.
    Completed,
    /// A previously committed result and associated publications were
    /// replayed.
    Replayed,
    /// The durable retry or terminal failure publications completed.
    FailurePublished,
}

/// Failure of one admitted command delivery, with no private event data.
#[derive(Debug, Error)]
pub enum WorkerServiceError {
    /// The lease renewal interval must be smaller than the lease duration.
    #[error("invalid worker service renewal interval")]
    InvalidRenewal,
    /// No approved native or scientific binding matches this step.
    #[error("worker service does not support this step")]
    UnsupportedStep,
    /// The published filter does not satisfy the native predicate schema.
    #[error("invalid published native filter")]
    InvalidNativeFilter,
    /// The published route has invalid parameters or branch labels.
    #[error("invalid published native route")]
    InvalidNativeRoute,
    /// The native filter task did not return a result.
    #[error("native filter task failed")]
    NativeTask,
    /// The command conflicts with the trusted broker coordinates or snapshot.
    #[error(transparent)]
    Admission(#[from] AdmissionError),
    /// The exact route could not be authorized to access the ledger.
    #[error(transparent)]
    Authorization(#[from] GolError),
    /// The claim or fenced write did not complete.
    #[error(transparent)]
    Ledger(#[from] LedgerError),
    /// A runtime name could not be derived from the trusted binding.
    #[error(transparent)]
    RuntimeIdentity(#[from] ModelError),
    /// The publication graph could not route the result.
    #[error(transparent)]
    Routing(#[from] DispatchError),
    /// Another worker holds a live lease for this command.
    #[error("command execution already in progress")]
    InProgress,
    /// The result did not match the admitted scope or worker result schema.
    #[error("invalid scientific result")]
    InvalidResult,
    /// A persisted retry could not be matched to the published policy.
    #[error("invalid durable retry decision")]
    InvalidRetry,
    /// Admission was deferred without consuming a business attempt.
    #[error("scientific runtime is saturated")]
    Backpressure,
    /// Runtime work may still be active and cannot be retried immediately.
    #[error("scientific execution cessation is unconfirmed")]
    CessationUnconfirmed,
    /// The sink returned without a confirmed disposition of its database
    /// writes.
    #[error("sink effect commit is unconfirmed")]
    SinkCommitUnconfirmed,
    /// Causal completion requires an exact durable effect receipt.
    #[error("causal effect commit is unconfirmed")]
    CausalCommitUnconfirmed,
    /// The identity worker returned without an atomic resolution result.
    #[error("identity outcome commit is unconfirmed")]
    IdentityCommitUnconfirmed,
    /// Evidence indexing lacks an exact committed journal receipt.
    #[error("HippoRAG2 effect commit is unconfirmed")]
    HippoRag2CommitUnconfirmed,
    /// A fresh Gateway permit or confirmed broker publication was unavailable.
    #[error(transparent)]
    Publish(#[from] GolPublishError<BrokerFailure>),
}

impl WorkerServiceError {
    /// Whether to retain an unacknowledged Kafka delivery and retry the exact
    /// command through full admission and ledger recovery under the same
    /// assignment.
    #[must_use]
    pub fn allows_local_redelivery(&self) -> bool {
        matches!(
            self,
            Self::Backpressure |
                Self::Authorization(GolError::Unavailable) |
                Self::Publish(
                    GolPublishError::Authorization(GolError::Unavailable) |
                        GolPublishError::Completion(GolError::Unavailable)
                )
        )
    }
}

/// Coordinates native steps, scientific execution and fenced persistence.
///
/// The caller owns command acknowledgement. Partial publication can be
/// replayed from the ledger with stable event IDs and fresh GOL permits.
pub struct WorkerService<L, R, P, A, C> {
    ledger: L,
    runtime: R,
    publisher: P,
    gate: GolPublicationGate<A>,
    clock: C,
    renew_every: Duration,
}

impl<
    L: ExecutionLedger,
    R: ScientificRuntime,
    P: CommandPublisher,
    A: AuthorizationPort,
    C: Clock,
> WorkerService<L, R, P, A, C>
{
    /// Configures one worker with an explicit clock for retry due dates.
    /// # Errors
    /// Rejects invalid renewal intervals.
    pub fn with_clock(
        ledger: L,
        runtime: R,
        publisher: P,
        gate: GolPublicationGate<A>,
        lease_duration: LeaseDuration,
        renew_every: Duration,
        clock: C,
    ) -> Result<Self, WorkerServiceError> {
        let lease = Duration::from_secs(
            lease_duration.seconds().unsigned_abs().into(),
        );
        if renew_every.is_zero() || renew_every > lease / 2 {
            return Err(WorkerServiceError::InvalidRenewal);
        }

        Ok(Self {
            ledger,
            runtime,
            publisher,
            gate,
            clock,
            renew_every,
        })
    }

    /// Returns the runtime so its owner can join workers during shutdown.
    #[must_use]
    pub fn into_runtime(self) -> R {
        self.runtime
    }

    /// Processes one broker command admitted to the exact publication and
    /// lane.
    ///
    /// On cancellation the broker delivery remains pending. The runtime
    /// adapter retains its reservation until native work settles. Only the
    /// active ledger fence can commit an outcome, and each actual broker send
    /// holds a fresh Gateway permit. Gateway restores a signed checkpoint
    /// for the exact durable bytes before any completed replay is published.
    ///
    /// # Errors
    ///
    /// Live admission, ownership, result validation, or release can fail.
    /// In these cases the caller retains delivery for recovery.
    #[tracing::instrument(
        name = "vision.command.handle",
        skip_all,
        fields(
            resource_class = ?lane,
            messaging.message.id = %command.event_id(),
            galadril.error.code = tracing::field::Empty
        )
    )]
    pub async fn handle<'binding>(
        &self,
        catalogue: &PublicationCatalog,
        lane: ResourceClass,
        command: PipelineCommand,
        binding: impl Into<WorkerBinding<'binding>> + Send,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let admitted = admit_command(catalogue, &command, lane)?;
        if admitted.step().requires_resolver_input_attestation() {
            self.verify_resolver_entry(&admitted).await?;
            return Err(WorkerServiceError::UnsupportedStep);
        }
        let work = binding.into().select(&admitted)?;
        let scope =
            transfer_scope(admitted.publication(), admitted.step(), &command)?;
        let proof = command.lineage().ok_or(GolError::Denied)?;
        let checkpoint_command =
            CheckpointCommand::new(command.event_id(), proof)?;
        let scheduled_gol = if admitted.is_scheduled() {
            let scheduled_scope = transfer_scope(
                admitted.publication(),
                admitted.step(),
                &command,
            )?;
            Some(
                self.gate
                    .authorize_scheduled(
                        scheduled_scope,
                        proof,
                        command.event_id(),
                    )
                    .await?,
            )
        } else {
            None
        };
        // An unsigned command cannot opt out by deleting its source
        // attributes.
        let scientific_entry =
            admitted.step().requires_scientific_entry_digest() &&
                admitted.publication().sources().any(|(_, source)| {
                    source
                        .entry_steps()
                        .iter()
                        .any(|id| id == command.step_id())
                });
        let native_input = if scientific_entry {
            let digest = CommandInputDigest::calculate(&command)?;
            self.gate
                .authorize_native_lookup(&scope, checkpoint_command, digest)
                .await?
                .ok_or(GolError::Denied)?;
            None
        } else if matches!(work, Work::Native(_)) {
            let digest = CommandInputDigest::calculate(&command)?;
            self.gate
                .authorize_native_lookup(&scope, checkpoint_command, digest)
                .await?
                .map(|verified| (digest, verified))
        } else {
            self.gate
                .authorize_lookup(&scope, checkpoint_command)
                .await?;
            None
        };
        let parent = if admitted.step().requires_scientific_entry_digest() &&
            !scientific_entry &&
            !admitted.is_scheduled()
        {
            Some(
                admitted
                    .step()
                    .single_parent(admitted.publication())
                    .ok_or(WorkerServiceError::InvalidResult)?,
            )
        } else {
            admitted.step().partition_parent(admitted.publication())
        };
        if let Some(parent) = parent {
            self.verify_parent(&command, parent).await?;
        }
        let execution = ExecutionCommand::new(
            command.identity().clone(),
            command.event_id(),
            command.correlation_id(),
            command.step_id(),
            command.attempt(),
        )?;
        let execution = if work.is_fenced() {
            execution.with_sink_lookup_payload(command.payload())?
        } else {
            execution
        };
        if let Some(result) = self.ledger.lookup_completed(&execution).await? {
            return self
                .replay_completed(admitted, scope, checkpoint_command, result)
                .await;
        }

        if let (Work::Native(binding), Some((input_digest, verified))) =
            (&work, native_input)
        {
            let capability = binding.preparation_capability();
            let native = VerifiedNativeWork {
                admitted,
                transfer: scope,
                binding,
                request: NativeRecoveryRequest {
                    command: checkpoint_command,
                    input_digest,
                    attempt: command.attempt(),
                    capability,
                },
                scope: VerifiedNativeRecovery::from_gateway(
                    &execution, capability, verified,
                )?,
            };
            return self.handle_verified_native(&execution, native).await;
        }

        let gol = if let Some(gol) = scheduled_gol {
            gol
        } else {
            self.gate
                .authorize_before_claim(
                    scope,
                    CommandAdmission::Lineage {
                        proof,
                        command_id: command.event_id(),
                    },
                )
                .await?
        };
        let execution = if work.is_fenced() {
            execution.with_sink_scope(gol.admission(), command.payload())?
        } else {
            execution
        };
        match self.ledger.claim_execution(&execution).await? {
            Claim::InProgress => Err(WorkerServiceError::InProgress),
            Claim::Completed(result) => {
                let scope = transfer_scope(
                    admitted.publication(),
                    admitted.step(),
                    &command,
                )?;
                self.replay_completed(
                    admitted,
                    scope,
                    checkpoint_command,
                    result,
                )
                .await
            },
            Claim::Failed(failure) => {
                let attempt = u32::try_from(failure.attempt())
                    .map_err(|_| WorkerServiceError::InvalidRetry)?;
                let delivery = Delivery { admitted, gol };
                self.replay_failure(&delivery, failure, attempt).await?;
                Ok(DeliveryOutcome::FailurePublished)
            },
            Claim::Acquired(lease) => {
                let delivery = Delivery { admitted, gol };
                self.execute_claim(&delivery, lease, work, checkpoint_command)
                    .await
            },
        }
    }

    async fn verify_resolver_entry(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<(), WorkerServiceError> {
        let command = admitted.command();
        let publication = admitted.publication();
        let step = admitted.step();
        let source = command
            .attributes()
            .get("source_id")
            .and_then(Value::as_str)
            .and_then(|id| publication.source(id));
        if admitted.is_scheduled() ||
            !source.is_some_and(|source| {
                source
                    .entry_steps()
                    .iter()
                    .any(|entry| entry == command.step_id())
            })
        {
            return Err(GolError::Denied.into());
        }

        let proof = command.lineage().ok_or(GolError::Denied)?;
        let scope = transfer_scope(publication, step, command)?;
        let checkpoint_command =
            CheckpointCommand::new(command.event_id(), proof)?;
        let digest = CommandInputDigest::calculate(command)?;
        self.gate
            .authorize_native_lookup(&scope, checkpoint_command, digest)
            .await?
            .ok_or(GolError::Denied)?;
        Ok(())
    }

    async fn replay_completed(
        &self,
        admitted: AdmittedCommand<'_>,
        scope: GolTransferScope,
        command: CheckpointCommand<'_>,
        stored: CompletedResult,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let checkpoint = stored.checkpoint().ok_or(GolError::Denied)?;
        let gol = self
            .gate
            .restore_checkpoint(
                scope,
                command,
                stored.wire().digest(),
                checkpoint,
            )
            .await?;
        let result = ResultEvent::replay(&admitted, stored.wire().decode()?)?;
        let successors = result.successors(&admitted)?;
        let delivery = Delivery { admitted, gol };
        self.publish_result(&delivery, result, successors).await?;
        Ok(DeliveryOutcome::Replayed)
    }

    async fn execute_claim(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        work: Work<'_>,
        command: CheckpointCommand<'_>,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        // A legacy handoff carries no digest of the broker payload. Keep
        // its prepared wire bound to its original admission.
        if let Some(wire) = self
            .ledger
            .prepared_completion(
                &lease,
                &StagingAdmission::parse(delivery.gol.admission())
                    .map_err(|_| LedgerError::InvalidCommand)?,
            )
            .await?
        {
            let result =
                ResultEvent::replay(&delivery.admitted, wire.decode()?)?;
            return self
                .seal_result(delivery, lease, command, result, wire)
                .await;
        }

        let lease = self.start_claim_execution(delivery, lease).await?;
        self.ledger.renew(&lease).await?;
        let started = Instant::now();
        let outcome = match work {
            Work::Scientific { binding, affinity } => match &binding.kind {
                ScientificStep::TransactionalSink => {
                    self.run_sink(delivery, binding, affinity, &lease).await
                },
                ScientificStep::Journaled(journaled) => {
                    self.run_journaled(
                        delivery, binding, affinity, *journaled, &lease,
                    )
                    .await
                },
                _ => {
                    self.run_scientific(delivery, binding, affinity, &lease)
                        .await
                },
            },
            Work::Native(binding) => binding
                .execute(delivery.command().payload())
                .await
                .map(|output| ScientificOutcome::Completed {
                    output: ExecutionOutput::Dynamic(output),
                }),
        };
        let result = match outcome {
            Err(WorkerServiceError::Backpressure) => {
                let diagnostic = ExecutionDiagnostic::new(
                    ErrorCode::Unavailable,
                    VisionPhase::Dispatch,
                );
                self.ledger.defer(lease, diagnostic).await?;
                return Err(WorkerServiceError::Backpressure);
            },
            Err(error) => return Err(error),

            Ok(ScientificOutcome::Completed { output }) => {
                match ResultEvent::completed(
                    delivery.command(),
                    started.elapsed(),
                    output.into_payload(),
                ) {
                    Ok(result) => result,
                    Err(WorkerServiceError::InvalidResult) => {
                        let diagnostic = ExecutionDiagnostic::new(
                            ErrorCode::InvalidResult,
                            VisionPhase::Result,
                        );
                        return self
                            .record_failure(
                                delivery,
                                lease,
                                ErrorCode::InvalidResult,
                                diagnostic,
                            )
                            .await;
                    },
                    Err(error) => return Err(error),
                }
            },
            Ok(ScientificOutcome::CommittedCausalFailure) => {
                let diagnostic = ExecutionDiagnostic::new(
                    ErrorCode::Internal,
                    VisionPhase::Handler,
                );
                self.ledger.fail_committed_causal(lease, diagnostic).await?;
                self.publish_failure(
                    delivery,
                    delivery.command().attempt(),
                    FailureDisposition::Terminal,
                    diagnostic,
                )
                .await?;
                return Ok(DeliveryOutcome::FailurePublished);
            },
            Ok(ScientificOutcome::Failed { failure }) => {
                return self
                    .record_failure(
                        delivery,
                        lease,
                        failure.code(),
                        failure.diagnostic(),
                    )
                    .await;
            },
        };

        let wire = ResultWire::new(result.body())?;
        self.seal_result(delivery, lease, command, result, wire)
            .await
    }

    /// Check the immutable producer through the tenant-scoped ledger after
    /// live handoff authorization and before any result lookup or effect.
    async fn verify_parent(
        &self,
        command: &PipelineCommand,
        parent: &StepRoute,
    ) -> Result<(), WorkerServiceError> {
        let upstream = ExecutionCommand::new(
            command.identity().clone(),
            wire::parent_command_id(command)?,
            command.correlation_id(),
            parent.id(),
            0,
        )?;
        let completed = self
            .ledger
            .lookup_completed(&upstream)
            .await?
            .filter(|result| result.checkpoint().is_some())
            .ok_or(WorkerServiceError::InvalidResult)?;
        wire::verify_parent_output(
            command,
            parent,
            &completed.wire().decode()?,
        )
    }

    async fn seal_result(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        command: CheckpointCommand<'_>,
        result: ResultEvent,
        wire: ResultWire,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let successors = result.successors(&delivery.admitted)?;
        self.ledger
            .stage_completion(
                &lease,
                &wire,
                &StagingAdmission::parse(delivery.gol.admission())
                    .map_err(|_| LedgerError::InvalidCommand)?,
            )
            .await?;
        let checkpoint = self
            .gate
            .issue_checkpoint(&delivery.gol, command, wire.digest())
            .await?;
        self.ledger.complete(lease, &wire, &checkpoint).await?;
        self.publish_result(delivery, result, successors).await?;
        Ok(DeliveryOutcome::Completed)
    }

    async fn start_claim_execution(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
    ) -> Result<ExecutionLease, WorkerServiceError> {
        if let Err(error) = self.start_execution(delivery).await {
            let code = if matches!(
                error,
                WorkerServiceError::Authorization(GolError::Denied)
            ) {
                ErrorCode::AccessDenied
            } else {
                ErrorCode::Unavailable
            };
            let diagnostic =
                ExecutionDiagnostic::new(code, VisionPhase::RunningLineage);
            if !lease.sink_effect_was_committed() {
                self.ledger.defer(lease, diagnostic).await?;
            }
            return Err(error);
        }
        Ok(lease)
    }

    async fn authorize_execution(
        &self,
        delivery: &Delivery<'_>,
    ) -> Result<(), WorkerServiceError> {
        let contract = GolExecutionContract::from_parameters(
            delivery.admitted.step().parameters(),
        )?;
        self.gate
            .authorize_execution(&delivery.gol, &contract)
            .await?;
        Ok(())
    }

    async fn start_execution(
        &self,
        delivery: &Delivery<'_>,
    ) -> Result<(), WorkerServiceError> {
        self.authorize_execution(delivery).await?;
        self.release(
            delivery,
            lineage_event(
                delivery.command(),
                "running",
                delivery.command().attempt(),
                None,
            ),
        )
        .await
    }

    async fn run_sink(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        if lease.sink_effect_was_committed() {
            return wire::committed_sink_outcome(delivery.command());
        }

        let outcome = self
            .run_scientific(delivery, binding, affinity, lease)
            .await;
        if matches!(
            outcome,
            Err(WorkerServiceError::Ledger(_) |
                WorkerServiceError::Backpressure)
        ) {
            return outcome;
        }

        let committed = self.ledger.sink_effect_committed(lease).await?;
        wire::sink_outcome(delivery.command(), outcome, committed)
    }

    async fn run_journaled(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        journaled: JournaledStep,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        if lease.sink_effect_was_committed() {
            return self
                .journaled_outcome(delivery.command(), lease, journaled)
                .await?
                .ok_or(journaled.unconfirmed());
        }

        let outcome = self
            .run_scientific(delivery, binding, affinity, lease)
            .await;
        if matches!(
            outcome,
            Err(WorkerServiceError::Ledger(_) |
                WorkerServiceError::Backpressure)
        ) {
            return outcome;
        }
        if let Some(committed) = self
            .journaled_outcome(delivery.command(), lease, journaled)
            .await?
        {
            return Ok(committed);
        }

        match (journaled, outcome) {
            (_, Ok(ScientificOutcome::Completed { .. })) => {
                Err(journaled.unconfirmed())
            },
            (
                JournaledStep::Identity,
                Ok(ScientificOutcome::Failed { failure }),
            ) if failure.code() == ErrorCode::ConcurrentConflict => {
                Err(WorkerServiceError::Backpressure)
            },
            (_, outcome) => outcome,
        }
    }

    async fn journaled_outcome(
        &self,
        command: &PipelineCommand,
        lease: &ExecutionLease,
        journaled: JournaledStep,
    ) -> Result<Option<ScientificOutcome>, WorkerServiceError> {
        match journaled {
            JournaledStep::Causal => self
                .ledger
                .effect_result(lease)
                .await?
                .map(|receipt| causal_outcome(command, receipt))
                .transpose(),
            JournaledStep::Identity => self
                .ledger
                .identity_output(lease)
                .await?
                .map(|output| wire::identity_outcome(command, output))
                .transpose(),
            JournaledStep::HippoRag2 => self
                .ledger
                .effect_result(lease)
                .await?
                .map(|receipt| {
                    hipporag2_projection(command.payload(), &receipt).map(
                        |output| ScientificOutcome::Completed {
                            output: ExecutionOutput::Dynamic(output),
                        },
                    )
                })
                .transpose(),
        }
    }

    async fn while_leased<T>(
        &self,
        lease: &ExecutionLease,
        work: impl Future<Output = T>,
    ) -> Result<T, LedgerError> {
        let renew = async {
            loop {
                sleep(self.renew_every).await;
                if let Err(error) = self.ledger.renew(lease).await {
                    break error;
                }
            }
        };
        tokio::select! {
            output = work => Ok(output),
            error = renew => Err(error),
        }
    }

    async fn run_scientific(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        let output = if let ScientificStep::PluginAlgorithm(capability) =
            &binding.kind
        {
            let input = match capability.envelope(&delivery.admitted) {
                Ok(input) => input,
                Err(WorkerServiceError::InvalidResult)
                    if capability.typed() =>
                {
                    return Ok(ScientificOutcome::diagnostic(
                        ErrorCode::InvalidResult,
                        VisionPhase::Result,
                    ));
                },
                Err(error) => return Err(error),
            };
            let execution = self.runtime.execute_plugin(
                WorkerInvocation {
                    affinity,
                    requirements: binding.requirements,
                    entrypoint: binding.step.clone().into(),
                    input,
                },
                capability.artifact_sha256(),
            );
            self.while_leased(lease, execution).await?
        } else {
            let input = if binding.is_fenced() {
                wire::fenced_command_payload(delivery, lease)?
            } else {
                command_payload(delivery)?
            };
            let execution = self.runtime.execute(WorkerInvocation {
                affinity,
                requirements: binding.requirements,
                entrypoint: binding.step.clone().into(),
                input,
            });
            self.while_leased(lease, execution).await?
        };

        match output {
            Ok(object) => Ok(binding
                .decode_result(&delivery.admitted, object.into_object())),
            Err(RuntimeDispatchError::Backpressure) => {
                Err(WorkerServiceError::Backpressure)
            },
            Err(RuntimeDispatchError::Unavailable) => {
                Ok(ScientificOutcome::diagnostic(
                    ErrorCode::Unavailable,
                    VisionPhase::Dispatch,
                ))
            },
            Err(RuntimeDispatchError::DeadlineExceeded) => {
                Ok(ScientificOutcome::diagnostic(
                    ErrorCode::DeadlineExceeded,
                    VisionPhase::Dispatch,
                ))
            },
            Err(RuntimeDispatchError::CessationUnconfirmed) => {
                Err(WorkerServiceError::CessationUnconfirmed)
            },
        }
    }
}

struct Delivery<'a> {
    admitted: AdmittedCommand<'a>,
    gol: AdmittedGolCommand,
}

impl Delivery<'_> {
    fn command(&self) -> &PipelineCommand {
        self.admitted.command()
    }
}

fn transfer_scope(
    publication: &Publication,
    step: &StepRoute,
    command: &PipelineCommand,
) -> Result<GolTransferScope, GolError> {
    let identity = publication.identity();
    let transfer = step
        .parameters()
        .get("gol_transfer_symbol_key")
        .and_then(Value::as_str)
        .ok_or(GolError::Denied)?;
    let source = command.storage_path().ok_or(GolError::Denied)?;

    GolTransferScope::new(
        identity.tenant_id(),
        identity.pipeline_id(),
        identity.revision_id(),
        step.id(),
        source,
        transfer,
    )
}

fn causal_outcome(
    command: &PipelineCommand,
    receipt: Map<String, Value>,
) -> Result<ScientificOutcome, WorkerServiceError> {
    match validate_causal_receipt(&receipt)? {
        CausalStatus::Completed => {
            let record = command
                .payload()
                .get("record")
                .and_then(Value::as_object)
                .ok_or(WorkerServiceError::InvalidResult)?;
            Ok(ScientificOutcome::Completed {
                output: ExecutionOutput::Causal {
                    record: record.clone(),
                    receipt,
                },
            })
        },
        CausalStatus::Failed => Ok(ScientificOutcome::CommittedCausalFailure),
    }
}

fn hipporag2_route(step: &StepRoute) -> bool {
    step.kind() == StepKind::Sink &&
        step.capability_id() == Some("core.output.hipporag2") &&
        step.capability_version()
            .is_none_or(|version| version == "1.0.0")
}

fn disposition(
    code: ErrorCode,
    attempt: u32,
    max_retries: u32,
) -> FailureDisposition {
    FailureDisposition::for_attempt(
        matches!(code, ErrorCode::Unavailable | ErrorCode::DeadlineExceeded),
        attempt,
        max_retries,
    )
}

#[cfg(test)]
#[path = "../../../tests/unit/worker/service.rs"]
mod tests;

#[cfg(test)]
#[path = "../../../tests/unit/worker/flow.rs"]
mod flow_tests;
