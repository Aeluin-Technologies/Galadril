//! Publishes durable execution outcomes under live GOL release authority.

use galadril_telemetry::contract::{
    ErrorCode, VisionPhase, emit_vision_step_failed,
};
use tokio::time::sleep;

use super::wire::{self, ResultEvent, lineage_event};
use super::{
    Delivery, DeliveryOutcome, WorkerService, WorkerServiceError, disposition,
    transfer_scope,
};
use crate::admission::PipelineCommand;
use crate::authorization::AuthorizationPort;
use crate::gol::GolHandoff;
use crate::ledger::{
    ExecutionDiagnostic, ExecutionLease, ExecutionLedger, FailureDisposition,
    PersistedFailure,
};
use crate::ports::{
    BrokerFailure, Clock, CommandPublisher, ScientificRuntime,
    WorkerDestination, WorkerPublication,
};

impl<
    L: ExecutionLedger,
    R: ScientificRuntime,
    P: CommandPublisher,
    A: AuthorizationPort,
    C: Clock,
> WorkerService<L, R, P, A, C>
{
    pub(super) async fn record_failure(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        code: ErrorCode,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let attempt = delivery.command().attempt();
        let disposition =
            disposition(code, attempt, delivery.admitted.step().max_retries());
        self.ledger.fail(lease, diagnostic, disposition).await?;
        self.publish_failure(delivery, attempt, disposition, diagnostic)
            .await?;
        Ok(DeliveryOutcome::FailurePublished)
    }

    pub(super) async fn replay_failure(
        &self,
        delivery: &Delivery<'_>,
        persisted: PersistedFailure,
        attempt: u32,
    ) -> Result<(), WorkerServiceError> {
        let failure = wire::decode_diagnostic(persisted.diagnostic().clone())?;
        let disposition = disposition(
            failure.code(),
            attempt,
            delivery.admitted.step().max_retries(),
        );
        let next = match disposition {
            FailureDisposition::Retry => attempt
                .checked_add(1)
                .and_then(|next| i32::try_from(next).ok()),
            FailureDisposition::Terminal => None,
        };
        if persisted.next_attempt() != next ||
            attempt < delivery.command().attempt()
        {
            return Err(WorkerServiceError::InvalidRetry);
        }

        self.publish_failure(
            delivery,
            attempt,
            disposition,
            failure.diagnostic(),
        )
        .await
    }

    pub(super) async fn publish_failure(
        &self,
        delivery: &Delivery<'_>,
        attempt: u32,
        disposition: FailureDisposition,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<(), WorkerServiceError> {
        let result_id = match disposition {
            FailureDisposition::Terminal => {
                let result = ResultEvent::failed(
                    delivery.command(),
                    attempt,
                    diagnostic.wire_value(),
                );
                let result_id = result.event_id();
                self.release(
                    delivery,
                    result.into_publication(
                        delivery.command(),
                        WorkerDestination::DeadLetter,
                    ),
                )
                .await?;
                Some(result_id)
            },
            FailureDisposition::Retry => {
                sleep(delivery.admitted.step().retry_delay()).await;
                let retry = delivery
                    .admitted
                    .retry_after(attempt, self.clock.now())
                    .ok_or(WorkerServiceError::InvalidRetry)?;
                if retry.lineage().is_some() {
                    let event = wire::command_publication(&retry)?;
                    self.release(delivery, event).await?;
                } else {
                    self.release_command(delivery, retry).await?;
                }
                None
            },
        };

        self.release(
            delivery,
            lineage_event(delivery.command(), "failed", attempt, result_id),
        )
        .await?;
        let occurrence = diagnostic.occurrence_id().to_string();
        let command = delivery.command().event_id().to_string();
        tracing::Span::current()
            .record("galadril.error.code", diagnostic.code().as_str());
        emit_vision_step_failed(
            diagnostic.code(),
            &occurrence,
            i64::from(attempt),
            diagnostic.phase(),
            None,
            &command,
        );
        emit_vision_step_failed(
            diagnostic.code(),
            &occurrence,
            i64::from(attempt),
            VisionPhase::Result,
            Some(matches!(disposition, FailureDisposition::Retry)),
            &command,
        );
        Ok(())
    }

    pub(super) async fn publish_result(
        &self,
        delivery: &Delivery<'_>,
        result: ResultEvent,
        successors: Vec<PipelineCommand>,
    ) -> Result<(), WorkerServiceError> {
        let command = delivery.command();
        let result_id = result.event_id();
        let attempt = result.attempt();
        self.release(
            delivery,
            result.into_publication(command, WorkerDestination::Results),
        )
        .await?;
        self.release(
            delivery,
            lineage_event(command, "completed", attempt, Some(result_id)),
        )
        .await?;

        for successor in successors {
            self.release_command(delivery, successor).await?;
        }
        Ok(())
    }

    pub(super) async fn release(
        &self,
        delivery: &Delivery<'_>,
        event: WorkerPublication,
    ) -> Result<(), WorkerServiceError> {
        self.gate
            .publish(&delivery.gol, None, |_| {
                self.publisher.publish(delivery.command().identity(), event)
            })
            .await?;
        Ok(())
    }

    async fn release_command(
        &self,
        delivery: &Delivery<'_>,
        mut recipient: PipelineCommand,
    ) -> Result<(), WorkerServiceError> {
        let publication = delivery.admitted.publication();
        let step = publication
            .step(recipient.step_id())
            .ok_or(WorkerServiceError::InvalidResult)?;
        let scope = transfer_scope(publication, step, &recipient)?;
        let handoff = GolHandoff::new(&scope, recipient.event_id());

        self.gate
            .publish(&delivery.gol, Some(handoff), |receipt| async {
                let receipt = receipt.ok_or(BrokerFailure::Rejected)?;
                recipient
                    .release(receipt.as_str().to_owned())
                    .map_err(|_| BrokerFailure::Rejected)?;
                let event = wire::command_publication(&recipient)
                    .map_err(|_| BrokerFailure::Rejected)?;
                self.publisher.publish(recipient.identity(), event).await
            })
            .await?;

        Ok(())
    }
}
