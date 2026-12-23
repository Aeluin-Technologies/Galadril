//! Retains actor reservations across cancellation and driver session faults.

use std::collections::HashMap;
use std::future::pending;
use std::num::{NonZeroU16, NonZeroUsize};
use std::time::Duration;

use serde_json::{Map, Value};
use thiserror::Error;
use tokio::process::Command;
use tokio::runtime::{Handle, TryCurrentError};
use tokio::sync::{mpsc, oneshot};
use tokio::task::{JoinError, JoinHandle};
use tokio::time::{Instant, sleep_until};

use crate::session::{ProcessLink, SessionError};
use crate::supervisor::{
    Affinity, ExecutionTicket, LifecycleError, Supervisor,
};
use crate::wire::{
    AdapterError, Operation, Outcome, RayActorIdentity, Requirements,
    ResourceVector, RuntimeName, WireError, WorkerId,
};

mod journal;
pub use journal::{RayClaim, RayJournal, RayJournalError, RayJournalFuture};

const EXECUTION_POLL_INTERVAL: Duration = Duration::from_millis(5);
const RETIREMENT_RETRIES: u8 = 8;
const RETIREMENT_INITIAL_DELAY: Duration = Duration::from_millis(250);
const RETIREMENT_MAX_DELAY: Duration = Duration::from_secs(30);

/// Admission and transport bounds for one trusted Ray driver.
#[derive(Clone, Copy)]
pub struct RayLimits {
    /// Controller capacity across all actor generations.
    pub capacity: ResourceVector,
    /// Maximum logical reservation held by any one tenant.
    pub tenant_capacity: ResourceVector,
    /// Maximum concurrent actor reservations, including quarantined
    /// generations.
    pub worker_limit: NonZeroUsize,
    /// Maximum queued invocations waiting for the active driver request.
    pub queue_capacity: NonZeroU16,
    /// Maximum time an unused actor remains eligible for warm reuse.
    pub idle_timeout: Duration,
    /// Maximum encoded bytes per request or response before its delimiter.
    pub max_frame_bytes: NonZeroUsize,
    /// Bound for each control exchange and the window to start late polls.
    pub operation_timeout: Duration,
    /// Result eligibility window starting before submission, across all
    /// polls.
    pub execution_timeout: Duration,
}

/// Whether the direct bridge process was reaped.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DriverExit {
    /// The bridge handled end-of-input and exited successfully.
    Graceful,
    /// The bridge exited unsuccessfully or had to be forced to stop.
    Ungraceful,
    /// The bridge's process exit could not be established.
    Unconfirmed,
}

/// Shutdown evidence for one driver session and its actor generations.
#[derive(Clone, Debug)]
pub struct RayShutdown {
    unconfirmed_workers: Vec<WorkerId>,
    driver_exit: DriverExit,
}

impl RayShutdown {
    /// Lists the generations requiring independent reconciliation before
    /// reuse.
    #[must_use]
    pub fn unconfirmed_workers(&self) -> &[WorkerId] {
        &self.unconfirmed_workers
    }

    /// Returns whether the bridge process exit itself was confirmed.
    #[must_use]
    pub const fn driver_exit(&self) -> DriverExit {
        self.driver_exit
    }
}

/// A failed Ray invocation, admission request or driver lifecycle operation.
#[derive(Debug, Error)]
pub enum RayError {
    /// No Tokio runtime owns the Ray bridge or its supervisor.
    #[error("Ray orchestration requires a Tokio runtime")]
    NoRuntime(#[source] TryCurrentError),
    /// The configured driver operation timeout cannot be used.
    #[error("invalid Ray operation timeout")]
    InvalidTimeout,
    /// The pending queue has no capacity for another invocation.
    #[error("Ray invocation queue is full")]
    QueueFull,
    /// The driver can no longer admit or transmit work.
    #[error("Ray driver is unavailable")]
    DriverUnavailable,
    /// The driver disappeared after accepting the invocation.
    #[error("Ray invocation completion was lost")]
    CompletionLost,
    /// An admitted actor exceeded the elapsed execution deadline.
    #[error("Ray invocation deadline elapsed without completion evidence")]
    InvocationDeadline,
    /// A result arrived after the deadline and was discarded after settlement.
    #[error("Ray invocation settled after its execution deadline")]
    DeadlineSettled,
    /// The caller abandoned its result before the invocation completed.
    #[error("Ray invocation was cancelled")]
    Cancelled,
    /// The orchestration owner failed before returning shutdown evidence.
    #[error("Ray orchestration owner exited unexpectedly")]
    Owner(#[source] JoinError),
    /// Resource admission was refused before scientific execution.
    #[error(transparent)]
    Admission(LifecycleError),
    /// The owner could not apply a required worker state transition.
    #[error(transparent)]
    Lifecycle(#[from] LifecycleError),
    /// Execution failed locally or returned a completed worker failure.
    #[error("Ray execution failed with a settled invocation")]
    Settled(#[source] SessionError),
    /// Durable generation state or owner liveness could not be confirmed.
    #[error(transparent)]
    Journal(#[from] RayJournalError),
    /// The correlated session or an operation in the worker failed.
    #[error(transparent)]
    Session(#[from] SessionError),
}

impl RayError {
    /// Returns whether scientific execution was declined or confirmed settled.
    ///
    /// Completion evidence does not establish whether earlier external
    /// writes succeeded. Those effects retain their idempotency obligations.
    #[must_use]
    pub const fn cessation_confirmed(&self) -> bool {
        matches!(
            self,
            Self::NoRuntime(_) |
                Self::InvalidTimeout |
                Self::QueueFull |
                Self::DriverUnavailable |
                Self::DeadlineSettled |
                Self::Admission(_) |
                Self::Settled(_)
        )
    }
}

type Payload = Map<String, Value>;

struct Invocation {
    affinity: Affinity,
    requirements: Requirements,
    entrypoint: RuntimeName,
    input: Payload,
    reply: oneshot::Sender<Result<Payload, RayError>>,
}

/// Owns admission and actor lifecycles for one Ray driver process.
///
/// One correlated control exchange can submit and collect work from
/// independent actor generations. Each generation holds at most one executing
/// call. Dropping a caller discards the result and leaves its reservation
/// active until the runtime proves completion or physical cessation. If the
/// driver link fails, all remaining worker reservations are quarantined. No
/// replacement driver is started by this owner.
pub struct RayOrchestrator {
    queue: mpsc::Sender<Invocation>,
    stop: Option<oneshot::Sender<()>>,
    owner: Option<JoinHandle<RayShutdown>>,
    finished: Option<RayShutdown>,
}

impl RayOrchestrator {
    /// Spawns the trusted driver supplied by deployment composition.
    ///
    /// The caller configures its executable, mode, cluster, environment and
    /// profile bindings. The active Tokio runtime must provide I/O and time.
    /// The first invocation can wait for driver and actor startup.
    ///
    /// # Errors
    /// Fails for an invalid timeout, missing Tokio runtime or launch error.
    pub fn spawn(
        command: Command,
        limits: RayLimits,
    ) -> Result<Self, RayError> {
        Self::spawn_with_journal(command, limits, None, Vec::new())
    }

    /// Starts a Ray owner after loading all outstanding durable reservations.
    ///
    /// The journal must already hold its exclusive writer epoch. Prior
    /// generations are quarantined and may only be retired. They never
    /// become warm workers of the replacement owner.
    ///
    /// # Errors
    /// Fails if owner liveness, historical claims or driver launch fails.
    pub async fn spawn_recoverable(
        command: Command,
        limits: RayLimits,
        mut journal: Box<dyn RayJournal>,
    ) -> Result<Self, RayError> {
        journal.ensure_owner().await?;
        let outstanding = journal.outstanding().await?;
        Self::spawn_with_journal(command, limits, Some(journal), outstanding)
    }

    fn spawn_with_journal(
        command: Command,
        limits: RayLimits,
        journal: Option<Box<dyn RayJournal>>,
        outstanding: Vec<RayClaim>,
    ) -> Result<Self, RayError> {
        let runtime = Handle::try_current().map_err(RayError::NoRuntime)?;
        let now = Instant::now();
        if limits.operation_timeout.is_zero() ||
            limits.execution_timeout.is_zero() ||
            now.checked_add(limits.execution_timeout)
                .and_then(|end| end.checked_add(limits.operation_timeout))
                .is_none() ||
            now.checked_add(limits.idle_timeout).is_none()
        {
            return Err(RayError::InvalidTimeout);
        }

        let mut supervisor = Supervisor::new(
            limits.capacity,
            limits.tenant_capacity,
            limits.worker_limit,
        );
        let mut workers = HashMap::new();
        for claim in outstanding {
            supervisor.restore_quarantined(
                claim.worker,
                claim.affinity.clone(),
                claim.requirements,
            )?;
            workers.insert(claim.worker, Generation::durable(claim));
        }

        let link = ProcessLink::spawn(command, limits.max_frame_bytes)?;
        let state = DriverOwner {
            link,
            available: true,
            supervisor,
            workers,
            active: HashMap::new(),
            execution_limit: limits.worker_limit,
            journal,
            journal_fenced: false,
            idle_timeout: limits.idle_timeout,
            operation_timeout: limits.operation_timeout,
            execution_timeout: limits.execution_timeout,
        };

        let (queue, waiting) =
            mpsc::channel(usize::from(limits.queue_capacity.get()));
        let (stop, ending) = oneshot::channel();
        let owner = runtime.spawn(state.run(waiting, ending));

        Ok(Self {
            queue,
            stop: Some(stop),
            owner: Some(owner),
            finished: None,
        })
    }

    /// Schedules one admitted scientific invocation under the supplied
    /// affinity.
    ///
    /// A warm actor is reused only for the same tenant, immutable binding,
    /// model, profile and requirements. Waiting calls hold a bounded queue
    /// slot.
    ///
    /// # Errors
    /// Fails on queue saturation, resource admission, driver faults or worker
    /// execution errors.
    pub async fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, RayError> {
        let (reply, result) = oneshot::channel();
        self.queue
            .try_send(Invocation {
                affinity,
                requirements,
                entrypoint,
                input,
                reply,
            })
            .map_err(|error| match error {
                mpsc::error::TrySendError::Full(_) => RayError::QueueFull,
                mpsc::error::TrySendError::Closed(_) => {
                    RayError::DriverUnavailable
                },
            })?;

        result.await.map_err(|_| RayError::CompletionLost)?
    }

    /// Finishes active work, rejects queued invocations and drains reachable
    /// actors.
    ///
    /// Calls can resume if the waiting future is dropped. A confirmed direct
    /// child exit never releases an unconfirmed remote generation. The caller
    /// must keep unresolved leases until independent reconciliation.
    ///
    /// # Errors
    /// Fails if the owner crashed before reporting the remaining generations.
    pub async fn shutdown(&mut self) -> Result<RayShutdown, RayError> {
        if let Some(report) = &self.finished {
            return Ok(report.clone());
        }
        if let Some(stop) = self.stop.take() {
            let _retired = stop.send(());
        }

        let owner = self.owner.as_mut().ok_or(RayError::DriverUnavailable)?;
        let joined = owner.await;
        self.owner = None;

        let report = joined.map_err(RayError::Owner)?;
        self.finished = Some(report.clone());

        Ok(report)
    }
}

#[derive(Default)]
struct Generation {
    expiry: Option<Instant>,
    claim: Option<RayClaim>,
    cessation_confirmed: bool,
    retirement_retries: u8,
}

impl Generation {
    fn durable(claim: RayClaim) -> Self {
        Self {
            claim: Some(claim),
            ..Self::default()
        }
    }
}

struct ActiveExecution {
    ticket: ExecutionTicket,
    reply: oneshot::Sender<Result<Payload, RayError>>,
    deadline: Instant,
    settle_by: Instant,
    poll_at: Instant,
}

struct DriverOwner {
    link: ProcessLink,
    available: bool,
    supervisor: Supervisor,
    workers: HashMap<WorkerId, Generation>,
    active: HashMap<WorkerId, ActiveExecution>,
    execution_limit: NonZeroUsize,
    journal: Option<Box<dyn RayJournal>>,
    journal_fenced: bool,
    idle_timeout: Duration,
    operation_timeout: Duration,
    execution_timeout: Duration,
}

impl DriverOwner {
    async fn run(
        mut self,
        mut waiting: mpsc::Receiver<Invocation>,
        mut stop: oneshot::Receiver<()>,
    ) -> RayShutdown {
        self.retire_tracked(true).await;
        loop {
            let next_expiry = self.next_expiry();
            let next_poll = self.next_poll();
            let invocation = tokio::select! {
                _ = &mut stop => break,
                worker = expired_worker(next_expiry) => {
                    self.retire_with_retry(worker).await;
                    continue;
                },
                worker = expired_worker(next_poll) => {
                    self.collect(worker).await;
                    continue;
                },
                invocation = waiting.recv(), if self.active.len() < self.execution_limit.get() => invocation,
            };
            let Some(invocation) = invocation else {
                break;
            };

            self.invoke(invocation).await;
        }

        drop(waiting);
        while let Some(next) = self.next_poll() {
            let worker = expired_worker(Some(next)).await;
            self.collect(worker).await;
        }
        self.drain().await
    }

    fn next_expiry(&self) -> Option<(WorkerId, Instant)> {
        self.workers
            .iter()
            .filter_map(|(&worker, generation)| {
                generation.expiry.map(|deadline| (worker, deadline))
            })
            .min_by_key(|(_, deadline)| *deadline)
    }

    fn next_poll(&self) -> Option<(WorkerId, Instant)> {
        self.active
            .iter()
            .map(|(&worker, execution)| (worker, execution.poll_at))
            .min_by_key(|(_, due)| *due)
    }

    async fn invoke(&mut self, invocation: Invocation) {
        let Invocation {
            affinity,
            requirements,
            entrypoint,
            input,
            reply,
        } = invocation;
        if reply.is_closed() {
            return;
        }
        let (worker, ticket) =
            match self.admit(affinity, requirements, &reply).await {
                Ok(admission) => admission,
                Err(error) => {
                    let _delivered = reply.send(Err(error));
                    return;
                },
            };

        // A single resident actor still needs a retained ObjectRef. A blocking
        // Execute would make the SDK get timeout a second execution budget.
        self.submit(worker, ticket, entrypoint, input, reply).await;
    }

    async fn admit(
        &mut self,
        affinity: Affinity,
        requirements: Requirements,
        reply: &oneshot::Sender<Result<Payload, RayError>>,
    ) -> Result<(WorkerId, ExecutionTicket), RayError> {
        if !self.available {
            return Err(RayError::DriverUnavailable);
        }
        let worker = match self.supervisor.warm_worker(&affinity, requirements)
        {
            Some(worker) => worker,
            None => self.start_worker(affinity, requirements, reply).await?,
        };
        if reply.is_closed() {
            return Err(RayError::Cancelled);
        }

        self.ensure_owner().await?;
        let ticket = self.supervisor.begin(worker)?;
        self.set_expiry(worker, None)?;
        Ok((worker, ticket))
    }

    async fn submit(
        &mut self,
        worker: WorkerId,
        ticket: ExecutionTicket,
        entrypoint: RuntimeName,
        input: Payload,
        reply: oneshot::Sender<Result<Payload, RayError>>,
    ) {
        let result = self.submit_on_actor(worker, entrypoint, input).await;
        match result {
            Ok((deadline, settle_by)) => {
                self.active.insert(
                    worker,
                    ActiveExecution {
                        ticket,
                        reply,
                        deadline,
                        settle_by,
                        poll_at: Instant::now(),
                    },
                );
            },
            Err(outcome) => {
                self.deliver(worker, ticket, Err(outcome), reply).await
            },
        }
    }

    async fn submit_on_actor(
        &mut self,
        worker: WorkerId,
        entrypoint: RuntimeName,
        input: Payload,
    ) -> Result<(Instant, Instant), RayError> {
        let deadline = Instant::now()
            .checked_add(self.execution_timeout)
            .ok_or(RayError::InvalidTimeout)?;
        let settle_by = deadline
            .checked_add(self.operation_timeout)
            .ok_or(RayError::InvalidTimeout)?;
        self.ack(Operation::BeginExecution {
            worker,
            entrypoint,
            input,
        })
        .await?;
        Ok((deadline, settle_by))
    }

    async fn observe(
        &mut self,
        worker: WorkerId,
        execution: &ActiveExecution,
    ) -> Result<Outcome, RayError> {
        let now = Instant::now();
        if execution.reply.is_closed() || now >= execution.deadline {
            // Cancellation revokes result delivery only. The actor still owns
            // its slot and the same reference must be observed to settlement.
            self.supervisor.cancel(execution.ticket)?;
        }
        if now >= execution.settle_by {
            return Err(RayError::InvocationDeadline);
        }

        // A rejected poll says nothing about the accepted computation.
        // Keep the shared control link's own independent exchange timeout.
        match self.call(Operation::PollExecution { worker }).await {
            Err(RayError::Session(error))
                if error.request_rejected_locally() ||
                    matches!(
                        error,
                        SessionError::Adapter(AdapterError::InvalidRequest)
                    ) =>
            {
                self.protocol_failure()
            },
            outcome => outcome,
        }
    }

    async fn collect(&mut self, worker: WorkerId) {
        let Some(mut execution) = self.active.remove(&worker) else {
            return;
        };
        let outcome = self.observe(worker, &execution).await;
        if matches!(outcome, Ok(Outcome::Pending)) {
            let now = Instant::now();
            let next_boundary = if now < execution.deadline {
                execution.deadline
            } else {
                execution.settle_by
            };
            execution.poll_at = now
                .checked_add(EXECUTION_POLL_INTERVAL)
                .map_or(next_boundary, |poll_at| poll_at.min(next_boundary));
            self.active.insert(worker, execution);
            return;
        }

        let result = self
            .finish(worker, execution.ticket, outcome, &execution.reply)
            .await;
        let reply = match result {
            Ok(_) | Err(RayError::Cancelled | RayError::Settled(_))
                if Instant::now() >= execution.deadline =>
            {
                Err(RayError::DeadlineSettled)
            },
            result => result,
        };
        let _delivered = execution.reply.send(reply);
    }

    async fn deliver(
        &mut self,
        worker: WorkerId,
        ticket: ExecutionTicket,
        outcome: Result<Outcome, RayError>,
        reply: oneshot::Sender<Result<Payload, RayError>>,
    ) {
        let result = self.finish(worker, ticket, outcome, &reply).await;
        let _delivered = reply.send(result);
    }

    async fn finish(
        &mut self,
        worker: WorkerId,
        ticket: ExecutionTicket,
        outcome: Result<Outcome, RayError>,
        reply: &oneshot::Sender<Result<Payload, RayError>>,
    ) -> Result<Payload, RayError> {
        if !execution_settled(&outcome) {
            self.supervisor.quarantine(worker)?;
            return match outcome {
                Err(error) => {
                    self.schedule_retirement(worker, &error);
                    Err(error)
                },
                Ok(_) => self.protocol_failure(),
            };
        }

        if let Err(error) = self.ensure_owner().await {
            self.supervisor.quarantine(worker)?;
            self.schedule_retirement(worker, &error);
            return Err(error);
        }

        if reply.is_closed() {
            self.supervisor.cancel(ticket)?;
        }
        let result_allowed = self.supervisor.finish(ticket)?;
        self.mark_warm(worker)?;
        if !result_allowed {
            return Err(RayError::Cancelled);
        }

        match outcome {
            Ok(Outcome::Result { output }) => Ok(output),
            Err(RayError::Session(error)) => Err(RayError::Settled(error)),
            Err(error) => Err(error),
            Ok(_) => self.protocol_failure(),
        }
    }

    async fn reserve_worker(
        &mut self,
        affinity: &Affinity,
        resources: Requirements,
        reply: &oneshot::Sender<Result<Payload, RayError>>,
    ) -> Result<WorkerId, RayError> {
        let rejected =
            match self.supervisor.reserve(affinity.clone(), resources) {
                Ok(worker) => return Ok(worker),
                Err(rejected) => rejected,
            };
        if !matches!(
            rejected,
            LifecycleError::WorkerLimit |
                LifecycleError::GlobalBudget |
                LifecycleError::TenantBudget
        ) {
            return Err(RayError::Admission(rejected));
        }

        let oldest = self
            .workers
            .iter()
            .filter_map(|(&worker, generation)| {
                generation.expiry.map(|expiry| (worker, expiry))
            })
            .filter(|(worker, _)| {
                self.supervisor
                    .can_replace_idle(*worker, affinity, resources)
            })
            .min_by_key(|(_, expiry)| *expiry);
        let Some((worker, _)) = oldest else {
            return Err(RayError::Admission(rejected));
        };
        if reply.is_closed() {
            return Err(RayError::Cancelled);
        }

        if let Err(error) = self.destroy_worker(worker).await {
            self.schedule_retirement(worker, &error);
            return Err(RayError::Admission(rejected));
        }
        if reply.is_closed() {
            return Err(RayError::Cancelled);
        }

        self.supervisor
            .reserve(affinity.clone(), resources)
            .map_err(RayError::Admission)
    }

    async fn start_worker(
        &mut self,
        affinity: Affinity,
        resources: Requirements,
        reply: &oneshot::Sender<Result<Payload, RayError>>,
    ) -> Result<WorkerId, RayError> {
        let profile = RuntimeName::from(affinity.profile().clone());
        let model = RuntimeName::from(affinity.model().clone());
        let worker = self.reserve_worker(&affinity, resources, reply).await?;
        self.workers.insert(worker, Generation::default());

        let result =
            self.provision(worker, affinity, resources, profile).await;
        if let Err(error) = result {
            if provisioning_rejected(&error) {
                self.supervisor.retire(worker)?;
                if let Err(failure) = self.release(worker).await {
                    self.supervisor.quarantine(worker)?;
                    self.schedule_retirement(worker, &failure);
                    return Err(failure);
                }
            } else {
                self.supervisor.quarantine(worker)?;
                self.schedule_retirement(worker, &error);
            }

            return Err(error);
        }

        if let Err(error) = self.ack(Operation::Load { worker, model }).await {
            // Keep the original load error and retain the reservation if
            // cleanup fails.
            self.retire_with_retry(worker).await;
            return Err(error);
        }
        self.supervisor.mark_ready(worker)?;
        self.mark_warm(worker)?;

        Ok(worker)
    }

    async fn provision(
        &mut self,
        worker: WorkerId,
        affinity: Affinity,
        resources: Requirements,
        profile: RuntimeName,
    ) -> Result<(), RayError> {
        let Some(journal) = &mut self.journal else {
            return self
                .ack(Operation::Start {
                    worker,
                    profile,
                    resources,
                })
                .await;
        };

        let nonce = WorkerId::fresh();
        let claim = RayClaim {
            worker,
            nonce,
            affinity,
            requirements: resources,
            identity: None,
        };
        let prepared = journal.prepare(&claim).await;
        let mut generation = Generation::durable(claim);
        // No backend request was sent when the prepare response was lost.
        generation.cessation_confirmed =
            matches!(prepared, Err(RayJournalError::Unavailable));
        *self.generation(worker)? = generation;
        self.observe_journal(prepared)?;

        let operation = Operation::StartRecoverable {
            worker,
            nonce,
            profile,
            resources,
        };
        let identity = self.identify(operation).await?;
        self.record_identity(worker, nonce, identity).await
    }

    async fn ensure_owner(&mut self) -> Result<(), RayError> {
        if self.journal_fenced {
            return Err(RayJournalError::Fenced.into());
        }
        if let Some(journal) = &mut self.journal {
            let checked = journal.ensure_owner().await;
            self.observe_journal(checked)?;
        }
        Ok(())
    }

    fn observe_journal<T>(
        &mut self,
        result: Result<T, RayJournalError>,
    ) -> Result<T, RayError> {
        if result
            .as_ref()
            .is_err_and(|error| *error == RayJournalError::Fenced)
        {
            self.journal_fenced = true;
            self.quarantine_all()?;
        }
        Ok(result?)
    }

    async fn identify(
        &mut self,
        operation: Operation,
    ) -> Result<RayActorIdentity, RayError> {
        match self.call(operation).await? {
            Outcome::Identity { identity } => Ok(identity),
            _ => self.protocol_failure(),
        }
    }

    async fn record_identity(
        &mut self,
        worker: WorkerId,
        nonce: WorkerId,
        identity: RayActorIdentity,
    ) -> Result<(), RayError> {
        let journal =
            self.journal.as_mut().ok_or(RayJournalError::InvalidClaim)?;
        let recorded = journal.record_identity(worker, nonce, &identity).await;
        self.observe_journal(recorded)?;
        let claim = self
            .generation(worker)?
            .claim
            .as_mut()
            .ok_or(RayJournalError::InvalidClaim)?;
        claim.identity = Some(identity);
        Ok(())
    }

    fn mark_warm(&mut self, worker: WorkerId) -> Result<(), RayError> {
        let deadline = Instant::now()
            .checked_add(self.idle_timeout)
            .ok_or(RayError::InvalidTimeout)?;

        self.set_expiry(worker, Some(deadline))
    }

    fn set_expiry(
        &mut self,
        worker: WorkerId,
        deadline: Option<Instant>,
    ) -> Result<(), RayError> {
        self.generation(worker)?.expiry = deadline;

        Ok(())
    }

    fn generation(
        &mut self,
        worker: WorkerId,
    ) -> Result<&mut Generation, RayError> {
        self.workers
            .get_mut(&worker)
            .ok_or(LifecycleError::UnknownWorker.into())
    }

    async fn retire_with_retry(&mut self, worker: WorkerId) {
        if let Err(error) = self.destroy_worker(worker).await {
            self.schedule_retirement(worker, &error);
        }
    }

    fn schedule_retirement(&mut self, worker: WorkerId, error: &RayError) {
        if !matches!(
            error,
            RayError::InvocationDeadline |
                RayError::Journal(RayJournalError::Unavailable) |
                RayError::Session(SessionError::Adapter(
                    AdapterError::Unavailable |
                        AdapterError::TerminationUnconfirmed
                ))
        ) {
            return;
        }

        let Some(generation) = self.workers.get_mut(&worker) else {
            return;
        };
        if generation.claim.is_none() ||
            self.journal_fenced ||
            !self.available && !generation.cessation_confirmed
        {
            return;
        }

        if let Some(delay) = retirement_delay(generation.retirement_retries) {
            generation.expiry = Instant::now().checked_add(delay);
            generation.retirement_retries += 1;
        }
    }

    async fn destroy_worker(
        &mut self,
        worker: WorkerId,
    ) -> Result<(), RayError> {
        self.set_expiry(worker, None)?;
        self.supervisor.retire(worker)?;
        let result = self.retire_on_ray(worker).await;
        if result.is_err() {
            self.supervisor.quarantine(worker)?;
        }
        result
    }

    async fn retire_on_ray(
        &mut self,
        worker: WorkerId,
    ) -> Result<(), RayError> {
        let confirmed = self.generation(worker)?.cessation_confirmed;
        if !self.available && !confirmed {
            return Err(RayError::DriverUnavailable);
        }
        self.ensure_owner().await?;
        if confirmed {
            return self.release(worker).await;
        }

        let operation = if let Some(claim) = &self.generation(worker)?.claim {
            let nonce = claim.nonce;
            let identity = match &claim.identity {
                Some(identity) => identity.clone(),
                None => {
                    let identity = self
                        .identify(Operation::Inspect { worker, nonce })
                        .await?;
                    self.record_identity(worker, nonce, identity.clone())
                        .await?;
                    identity
                },
            };
            Operation::Reconcile {
                worker,
                nonce,
                identity,
            }
        } else {
            Operation::Destroy { worker }
        };
        self.ack(operation).await?;
        self.release(worker).await
    }

    async fn release(&mut self, worker: WorkerId) -> Result<(), RayError> {
        let generation = self.generation(worker)?;
        generation.cessation_confirmed = true;
        let nonce = generation.claim.as_ref().map(|claim| claim.nonce);
        if let Some(nonce) = nonce {
            let journal =
                self.journal.as_mut().ok_or(RayJournalError::InvalidClaim)?;
            let retired = journal.confirm_retired(worker, nonce).await;
            self.observe_journal(retired)?;
        }

        self.supervisor.confirm_terminated(worker)?;
        self.workers.remove(&worker);

        Ok(())
    }

    async fn ack(&mut self, operation: Operation) -> Result<(), RayError> {
        match self.call(operation).await? {
            Outcome::Ack => Ok(()),
            _ => self.protocol_failure(),
        }
    }

    async fn call(
        &mut self,
        operation: Operation,
    ) -> Result<Outcome, RayError> {
        if !self.available {
            return Err(RayError::DriverUnavailable);
        }

        let result = self.link.call(operation, self.operation_timeout).await;
        if let Err(error) = &result &&
            !matches!(error, SessionError::Adapter(_)) &&
            !error.request_rejected_locally()
        {
            self.quarantine_all()?;
        }

        Ok(result?)
    }

    fn protocol_failure<T>(&mut self) -> Result<T, RayError> {
        self.quarantine_all()?;
        Err(SessionError::Protocol(WireError::UnexpectedOutcome).into())
    }

    fn quarantine_all(&mut self) -> Result<(), RayError> {
        self.available = false;
        for (_, execution) in self.active.drain() {
            let _delivered =
                execution.reply.send(Err(RayError::CompletionLost));
        }
        for (&worker, generation) in &mut self.workers {
            self.supervisor.quarantine(worker)?;
            if self.journal_fenced || !generation.cessation_confirmed {
                generation.expiry = None;
            }
        }

        Ok(())
    }

    async fn retire_tracked(&mut self, retry_failed: bool) {
        let workers: Vec<_> = self.workers.keys().copied().collect();
        for worker in workers {
            if let Err(error) = self.destroy_worker(worker).await &&
                retry_failed
            {
                self.schedule_retirement(worker, &error);
            }
        }
    }

    async fn drain(mut self) -> RayShutdown {
        self.retire_tracked(false).await;
        let driver_exit =
            match self.link.stop_gracefully(self.operation_timeout).await {
                Ok(exit) if !exit.forced && exit.status.success() => {
                    DriverExit::Graceful
                },
                Ok(_) => DriverExit::Ungraceful,
                Err(_) => DriverExit::Unconfirmed,
            };
        RayShutdown {
            unconfirmed_workers: self.workers.into_keys().collect(),
            driver_exit,
        }
    }
}

fn retirement_delay(retries: u8) -> Option<Duration> {
    (retries < RETIREMENT_RETRIES).then(|| {
        RETIREMENT_INITIAL_DELAY
            .saturating_mul(2_u32.pow(u32::from(retries)))
            .min(RETIREMENT_MAX_DELAY)
    })
}

async fn expired_worker(next: Option<(WorkerId, Instant)>) -> WorkerId {
    let Some((worker, deadline)) = next else {
        return pending().await;
    };
    sleep_until(deadline).await;

    worker
}

fn provisioning_rejected(error: &RayError) -> bool {
    match error {
        RayError::Session(SessionError::Adapter(
            AdapterError::InvalidRequest |
            AdapterError::UnknownProfile |
            AdapterError::WorkerBusy,
        )) => true,
        RayError::Session(error) => error.request_rejected_locally(),
        _ => false,
    }
}

fn execution_settled(result: &Result<Outcome, RayError>) -> bool {
    match result {
        Ok(Outcome::Result { .. }) |
        Err(RayError::Session(SessionError::Adapter(
            AdapterError::InvalidRequest | AdapterError::WorkerFailure,
        ))) => true,
        Err(RayError::Session(error)) => error.request_rejected_locally(),
        _ => false,
    }
}

impl crate::runtime::WorkerRuntime for RayOrchestrator {
    type Error = RayError;
    type Shutdown = RayShutdown;

    async fn execute(
        &self,
        invocation: crate::runtime::WorkerInvocation,
    ) -> Result<crate::runtime::WorkerReply, Self::Error> {
        Self::execute(
            self,
            invocation.affinity,
            invocation.requirements,
            invocation.entrypoint.into_runtime_name(),
            invocation.input,
        )
        .await
        .map(Into::into)
    }

    async fn shutdown(&mut self) -> Result<Self::Shutdown, Self::Error> {
        Self::shutdown(self).await
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/ray/backend.rs"]
mod tests;
