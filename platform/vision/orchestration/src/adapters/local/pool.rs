//! A bounded controller for directly supervised scientific processes.

use std::collections::HashMap;
use std::num::{NonZeroU16, NonZeroUsize};
use std::time::Duration;

use serde_json::{Map, Value};
use thiserror::Error;
use tokio::runtime::Handle;
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;

use crate::model::{Requirements, RuntimeName};
use crate::process::ProcessError;
pub use crate::session::{LocalProfile, ProfileError, SessionError};
use crate::supervisor::{Affinity, LifecycleError, Supervisor};

mod owner;

impl crate::runtime::WorkerRuntime for LocalOrchestrator {
    type Error = ExecutionError;
    type Shutdown = ();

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
#[path = "../../../tests/unit/worker/pool.rs"]
mod tests;

/// Local admission capacity and lifecycle deadlines.
///
/// The controller bounds waiting commands separately from the worker and
/// resource reservations enforced by its [`Supervisor`].
pub struct LocalPolicy {
    /// Maximum commands queued before admission.
    pub queue_capacity: NonZeroU16,
    /// Maximum encoded bytes in either direction of a process exchange.
    pub max_frame_bytes: NonZeroUsize,
    /// Maximum time an unused worker remains eligible for warm reuse.
    pub idle_timeout: Duration,
    /// Deadline budget for each provisioning or retirement exchange.
    pub lifecycle_timeout: Duration,
    /// Deadline budget for each admitted execution.
    pub execution_timeout: Duration,
}

/// A trusted local execution endpoint with one owner for all reservations.
///
/// The owner accepts bounded commands and drives worker transitions while
/// independent tasks own process sessions during I/O. Callers may abandon
/// an exchange without dropping its execution task or releasing capacity.
pub struct LocalOrchestrator {
    commands: mpsc::Sender<Job>,
    close: Option<oneshot::Sender<()>>,
    owner: Option<JoinHandle<Result<(), ExecutionError>>>,
    shutdown_confirmed: bool,
}

impl LocalOrchestrator {
    /// Starts a local controller without provisioning any workers.
    ///
    /// Profile configuration is operator-controlled. The Tokio runtime must
    /// provide I/O and time and stay active until shutdown completes.
    ///
    /// # Errors
    ///
    /// Returns an error when there is no active Tokio runtime.
    pub fn start(
        supervisor: Supervisor,
        profiles: HashMap<RuntimeName, LocalProfile>,
        policy: LocalPolicy,
    ) -> Result<Self, ExecutionError> {
        let runtime =
            Handle::try_current().map_err(|_| ExecutionError::NoRuntime)?;
        let (commands, receiver) =
            mpsc::channel(usize::from(policy.queue_capacity.get()));
        let (close, shutdown) = oneshot::channel();
        let owner = runtime.spawn(owner::run(
            supervisor, profiles, policy, receiver, shutdown,
        ));

        Ok(Self {
            commands,
            close: Some(close),
            owner: Some(owner),
            shutdown_confirmed: false,
        })
    }

    /// Schedules one previously authorized, immutable binding.
    ///
    /// Dropping the waiting future abandons its result. Active execution and
    /// process termination continue under the controller's supervision.
    ///
    /// # Errors
    ///
    /// Admission fails on saturation, an unavailable profile, or exhausted
    /// resource budgets. Admitted work can additionally fail at the runtime
    /// boundary. Consult [`ExecutionError::cessation_confirmed`] before a
    /// retry.
    ///
    /// One command may wait outside the submission queue for an idle worker's
    /// confirmed exit when controller capacity is exhausted.
    pub async fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, ExecutionError> {
        let (reply, result) = oneshot::channel();
        self.commands
            .try_send(Job {
                affinity,
                requirements,
                execution: Execution {
                    entrypoint,
                    input,
                    reply,
                },
            })
            .map_err(|error| match error {
                mpsc::error::TrySendError::Full(_) => {
                    ExecutionError::Saturated
                },
                mpsc::error::TrySendError::Closed(_) => ExecutionError::Closed,
            })?;

        result.await.map_err(|_| ExecutionError::CompletionLost)?
    }

    /// Stops admitting work, drains active operations and joins all local
    /// tasks.
    ///
    /// Shutdown continues when the caller drops this future. Await another
    /// call to observe completion. Keep the Tokio runtime alive until it
    /// returns.
    ///
    /// # Errors
    ///
    /// Returns an error if retirement failed or a process's exit is
    /// unconfirmed.
    pub async fn shutdown(&mut self) -> Result<(), ExecutionError> {
        drop(self.close.take());
        if self.shutdown_confirmed {
            return Ok(());
        }

        let owner =
            self.owner.as_mut().ok_or(ExecutionError::CompletionLost)?;
        let joined = owner.await;
        self.owner = None;

        joined.map_err(ExecutionError::TaskLost)??;
        self.shutdown_confirmed = true;

        Ok(())
    }
}

/// A failure in local worker admission, execution or supervision.
#[derive(Debug, Error)]
pub enum ExecutionError {
    /// An executor must start its owner inside Tokio.
    #[error("local orchestrator requires a Tokio runtime")]
    NoRuntime,
    /// The bounded queue is full.
    #[error("local command queue is saturated")]
    Saturated,
    /// Admissions stopped before this command reached scientific execution.
    #[error("local admissions are closed")]
    Closed,
    /// The requested profile is unavailable in the operator catalogue.
    #[error("unknown local worker profile")]
    UnknownProfile,
    /// The supervisor rejected resource admission.
    #[error(transparent)]
    Admission(#[from] LifecycleError),
    /// Runtime work failed and the process has stopped.
    #[error("local worker failed")]
    Worker(#[source] SessionError),
    /// A process could have been launched or continued without confirmation of
    /// exit.
    #[error("local worker termination is unconfirmed")]
    UnconfirmedStop(#[source] SessionError),
    /// A worker task completed without a usable result.
    #[error("local orchestration task was lost")]
    TaskLost(#[source] tokio::task::JoinError),
    /// The completion result is unavailable and cessation cannot be
    /// established.
    #[error("local execution completion was lost")]
    CompletionLost,
    /// The controller detected an internal lifecycle invariant failure.
    #[error("local worker lifecycle became inconsistent")]
    State(#[source] LifecycleError),
    /// Shutdown left one or more resource reservations unconfirmed.
    #[error("local shutdown has unconfirmed worker reservations")]
    QuarantinedWorkers,
}

impl ExecutionError {
    /// Returns whether an admitted exchange hit its deadline and was reaped.
    #[must_use]
    pub const fn deadline_exceeded(&self) -> bool {
        matches!(
            self,
            Self::Worker(SessionError::Process(ProcessError::Deadline))
        )
    }

    /// Returns whether admission was refused or the direct process is known
    /// stopped.
    ///
    /// This evidence covers a direct process with the [`LocalProfile`]
    /// contract. External effects still require their own idempotency
    /// guarantees.
    #[must_use]
    pub const fn cessation_confirmed(&self) -> bool {
        matches!(
            self,
            Self::NoRuntime |
                Self::Saturated |
                Self::Closed |
                Self::UnknownProfile |
                Self::Admission(_) |
                Self::Worker(_)
        )
    }
}

type Output = Map<String, Value>;
type Reply = oneshot::Sender<Result<Output, ExecutionError>>;

struct Job {
    affinity: Affinity,
    requirements: Requirements,
    execution: Execution,
}

struct Execution {
    entrypoint: RuntimeName,
    input: Map<String, Value>,
    reply: Reply,
}

fn respond(reply: Reply, result: Result<Output, ExecutionError>) {
    // A caller may have already abandoned the result.
    drop(reply.send(result));
}
