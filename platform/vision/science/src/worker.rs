//! Run the regular worker's causal recovery path in isolation. No external
//! publisher, unverified scientific runtime or unrestricted ledger is exposed.

mod ledger;

use std::sync::Mutex;
use std::time::Duration;

use eskg_postgres::{Authority, Command, Guard, Head, PgCoupled, Refused};
use galadril_vision::StudyTransaction;
use galadril_vision::admission::{PipelineCommand, admit_command};
use galadril_vision::authorization::AuthorizationPort;
use galadril_vision::clock::SystemClock;
use galadril_vision::execution_policy::EventKey;
use galadril_vision::gol::GolPublicationGate;
use galadril_vision::ledger::{LeaseDuration, LedgerError};
use galadril_vision::publication::{
    PublicationCatalog, PublicationId, ResourceClass, StepKind,
};
use galadril_vision::worker_service::{
    BrokerFailure, CommandPublisher, DeliveryOutcome, RuntimeDispatchError,
    ScientificBinding, ScientificRuntime, WorkerDestination,
    WorkerPublication, WorkerService,
};
use sqlx::postgres::PgConnectOptions;
use sqlx::{Connection, PgConnection};
use vision_orchestration::runtime::{WorkerInvocation, WorkerReply};

use crate::{Marker, Study};

/// Each action requires its own live authorization in addition to a
/// historical and current permit on the whole journal operation.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RecoveryStep {
    /// Recover a completed effect before reissuing a claim.
    Lookup,
    /// Reclaim an expired attempt.
    Reclaim,
    /// Extend the current claim.
    Renew,
    /// Read the already committed effect.
    Effect,
    /// Read prepared bytes.
    Prepared,
    /// Stage a checkpoint candidate.
    Prepare,
    /// Complete under an exact checkpoint.
    Complete,
    /// Count a local result event, with no external handoff.
    ObserveResult,
    /// Count a local lineage event.
    ObserveLineage,
}

/// Trusted host boundary. Authenticate the full original command, event
/// (including its issuer and proof), pin and operation before each action.
/// Refuse changes to execution policy and all unapproved destinations.
pub trait RecoveryAuthority: Authority + Sync {
    /// Retained through the journal transaction, independently of read rights.
    type RecoveryPermit<'a>: Guard + Send + Sync
    where
        Self: 'a;
    /// Authorize exactly one local transition. No implied release permission.
    ///
    /// # Errors
    /// Deny missing or revoked evidence, stale heads and substituted input.
    fn admit_recovery(
        &self,
        command: &Command,
        pinned: Head,
        event: &PipelineCommand,
        step: RecoveryStep,
    ) -> Result<Self::RecoveryPermit<'_>, Refused>;
}

/// Private, terminal causal step. Only a pinned activation may be resumed.
/// Worker events are verified locally and discarded. No broker
/// acknowledgement.
pub struct RecoveryWorker<'a, A> {
    study: &'a Study<'a, A>,
    pinned: Head,
    options: &'a PgConnectOptions,
    catalog: &'a PublicationCatalog,
    binding: &'a ScientificBinding,
    duration: LeaseDuration,
}

impl<'a, A: RecoveryAuthority> RecoveryWorker<'a, A>
where
    for<'p> A::Permit<'p>: Send + Sync,
{
    /// Use a trusted, fixed role and host-selected step and journal scope.
    pub const fn new(
        study: &'a Study<'a, A>,
        pinned: Head,
        options: &'a PgConnectOptions,
        catalog: &'a PublicationCatalog,
        binding: &'a ScientificBinding,
        duration: LeaseDuration,
    ) -> Self {
        Self {
            study,
            pinned,
            options,
            catalog,
            binding,
            duration,
        }
    }

    /// Drive the same admission, renewal, checkpoint and replay paths as
    /// the broker worker. No new computation or publication is possible.
    ///
    /// # Errors
    /// Any uncertainty requires another attempt under fresh authorization.
    pub async fn handle(
        &self,
        event: PipelineCommand,
        gate: GolPublicationGate<impl AuthorizationPort>,
    ) -> Result<DeliveryOutcome, Refused> {
        let admitted =
            admit_command(self.catalog, &event, ResourceClass::Causal)
                .map_err(|_| Refused)?;
        if admitted.step().kind() != StepKind::Causal ||
            !admitted
                .step()
                .successors(
                    galadril_vision::publication::StepDecision::Continue,
                )
                .map_err(|_| Refused)?
                .is_empty()
        {
            return Err(Refused);
        }
        let original = PipelineCommand::decode(
            &serde_json::to_vec(&event).map_err(|_| Refused)?,
        )
        .map_err(|_| Refused)?;
        let session = Session {
            worker: self,
            event: original,
            observed: Mutex::new(Observed::Pending),
        };
        let service = WorkerService::with_clock(
            &session,
            NoDispatch,
            &session,
            gate,
            self.duration,
            Duration::from_millis(500),
            SystemClock,
        )
        .map_err(|_| Refused)?;
        let outcome = service
            .handle(self.catalog, ResourceClass::Causal, event, self.binding)
            .await
            .map_err(|_| Refused)?;
        session.finish(outcome)
    }
}

struct NoDispatch;

impl ScientificRuntime for NoDispatch {
    async fn execute(
        &self,
        _: WorkerInvocation,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        Err(RuntimeDispatchError::CessationUnconfirmed)
    }
}

struct Session<'a, A> {
    worker: &'a RecoveryWorker<'a, A>,
    event: PipelineCommand,
    observed: Mutex<Observed>,
}

/// One local observation sequence. A replay starts at the result, while
/// reclaiming an unfinished attempt may first emit a running event.
#[derive(Clone, Copy)]
enum Observed {
    Pending,
    Running,
    Result(EventKey),
    Completed,
}

impl Observed {
    fn next(
        self,
        command: &PipelineCommand,
        event: &WorkerPublication,
    ) -> Result<Self, BrokerFailure> {
        match (self, event.destination) {
            (Self::Pending | Self::Running, WorkerDestination::Results) => {
                Ok(Self::Result(event.key))
            },
            (Self::Pending, WorkerDestination::Lineage)
                if event.matches_recovery_lineage(command, None) =>
            {
                Ok(Self::Running)
            },
            (Self::Result(key), WorkerDestination::Lineage)
                if event.matches_recovery_lineage(command, Some(key)) =>
            {
                Ok(Self::Completed)
            },
            _ => Err(BrokerFailure::Rejected),
        }
    }
}

impl<A: RecoveryAuthority> Session<'_, A>
where
    for<'p> A::Permit<'p>: Send + Sync,
{
    fn finish(
        self,
        outcome: DeliveryOutcome,
    ) -> Result<DeliveryOutcome, Refused> {
        match (outcome, self.observed.into_inner()) {
            (
                DeliveryOutcome::Completed | DeliveryOutcome::Replayed,
                Ok(Observed::Completed),
            ) => Ok(outcome),
            _ => Err(Refused),
        }
    }

    fn observation_step(
        &self,
        scope: &PublicationId,
        event: &WorkerPublication,
    ) -> Result<RecoveryStep, BrokerFailure> {
        if scope != self.event.identity() ||
            event.correlation_id.as_uuid() != self.event.correlation_id() ||
            event.payload.get("event_id") !=
                Some(&serde_json::json!(event.key.as_uuid())) ||
            event.payload.get("command_id") !=
                Some(&serde_json::json!(self.event.event_id()))
        {
            return Err(BrokerFailure::Rejected);
        }
        match event.destination {
            WorkerDestination::Lineage => Ok(RecoveryStep::ObserveLineage),
            WorkerDestination::Results => Ok(RecoveryStep::ObserveResult),
            _ => Err(BrokerFailure::Rejected),
        }
    }

    async fn run<T>(
        &self,
        step: RecoveryStep,
        action: impl AsyncFnOnce(StudyTransaction<'_>) -> Result<T, LedgerError>,
    ) -> Result<T, LedgerError> {
        let study = self.worker.study;
        let pin = self.worker.pinned;
        let permit = study
            .host
            .admit_recovery(study.command, pin, &self.event, step)
            .map_err(|_| LedgerError::ScopeConflict)?;
        let marker = Marker {
            execution: &study.execution,
            lease: None,
        };
        let mut conn = tokio::time::timeout(
            Duration::from_secs(10),
            PgConnection::connect_with(self.worker.options),
        )
        .await
        .map_err(|_| LedgerError::Storage)??;
        let read =
            eskg_postgres::admit_current(&study.owner, study.command, pin)
                .map_err(|_| LedgerError::ScopeConflict)?;
        PgCoupled(&mut conn, &marker)
            .resume(read, &permit, async move |conn| {
                let row = study
                    .execution
                    .worker(conn, &pin.digest, &self.event)
                    .await
                    .map_err(|_| Refused)?;
                action(row).await.map_err(|_| Refused)
            })
            .await
            .map_err(|_| LedgerError::ScopeConflict)
    }
}

impl<A: RecoveryAuthority> CommandPublisher for &Session<'_, A>
where
    for<'p> A::Permit<'p>: Send + Sync,
{
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        let step = self.observation_step(scope, &event)?;
        self.run(step, async |mut tx| {
            if step == RecoveryStep::ObserveResult {
                tx.verify_result(&event.payload).await?;
            }
            Ok(())
        })
        .await
        .map_err(|_| BrokerFailure::Rejected)?;
        // Advance only after both authorization and transaction commit.
        // Never hold the local observation lock across an await.
        let mut observed =
            self.observed.lock().map_err(|_| BrokerFailure::Rejected)?;
        *observed = observed.next(&self.event, &event)?;
        Ok(())
    }
}
