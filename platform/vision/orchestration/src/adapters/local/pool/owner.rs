//! Single-owner loop coordinating Local worker admission, execution and
//! retirement.

use std::collections::HashMap;
use std::future::pending;
use std::mem;
use std::time::Duration;

use tokio::process::Command;
use tokio::sync::{mpsc, oneshot};
use tokio::task::{Id, JoinError, JoinSet};
use tokio::time::{Instant, sleep_until};

use super::{
    Execution, ExecutionError, Job, LocalPolicy, Output, Reply, respond,
};
use crate::model::{Requirements, RuntimeName, WorkerId};
use crate::session::{LocalProfile, ProcessSession, SessionError};
use crate::supervisor::{ExecutionTicket, LifecycleError, Supervisor};

struct IdleWorker {
    session: ProcessSession,
    expires_at: Instant,
}

struct Replacement {
    retiring: WorkerId,
    job: Job,
    admission_error: LifecycleError,
}

enum Completion {
    Started {
        execution: Execution,
        result: Result<ProcessSession, ExecutionError>,
    },
    Executed {
        ticket: ExecutionTicket,
        reply: Reply,
        result: Result<(ProcessSession, Output), ExecutionError>,
    },
    Retired(Result<(), ExecutionError>),
}

struct Owner {
    supervisor: Supervisor,
    profiles: HashMap<RuntimeName, LocalProfile>,
    policy: LocalPolicy,
    idle: HashMap<WorkerId, IdleWorker>,
    tasks: JoinSet<Completion>,
    assigned: HashMap<Id, WorkerId>,
    replacement: Option<Replacement>,
    closing: bool,
    shutdown_error: Option<ExecutionError>,
    quarantined: bool,
}

pub(super) async fn run(
    supervisor: Supervisor,
    profiles: HashMap<RuntimeName, LocalProfile>,
    policy: LocalPolicy,
    mut commands: mpsc::Receiver<Job>,
    mut shutdown: oneshot::Receiver<()>,
) -> Result<(), ExecutionError> {
    let mut owner = Owner {
        supervisor,
        profiles,
        policy,
        idle: HashMap::new(),
        tasks: JoinSet::new(),
        assigned: HashMap::new(),
        replacement: None,
        closing: false,
        shutdown_error: None,
        quarantined: false,
    };

    loop {
        let expires_at =
            owner.idle.values().map(|worker| worker.expires_at).min();
        tokio::select! {
            biased;
            _ = &mut shutdown => break,
            Some(joined) = owner.tasks.join_next_with_id(), if !owner.tasks.is_empty() => {
                owner.observe(joined);
            }
            () = wait_for_expiry(expires_at) => owner.expire_idle(),
            job = commands.recv() => match job {
                Some(job) => owner.admit(job, true),
                None => break,
            }
        }
    }

    commands.close();
    while let Ok(job) = commands.try_recv() {
        respond(job.execution.reply, Err(ExecutionError::Closed));
    }

    owner.drain().await
}

impl Owner {
    fn admit(&mut self, job: Job, may_replace: bool) {
        let Job {
            affinity,
            requirements,
            execution,
        } = job;
        if execution.reply.is_closed() {
            return;
        }

        if let Some(worker) =
            self.supervisor.warm_worker(&affinity, requirements)
        {
            if let Some(idle) = self.idle.remove(&worker) {
                self.begin(worker, idle.session, execution);
            } else {
                self.quarantine(worker);
                respond(
                    execution.reply,
                    Err(ExecutionError::State(LifecycleError::InvalidState)),
                );
            }
            return;
        }

        let Some(profile) = self.profiles.get(affinity.profile().as_str())
        else {
            respond(execution.reply, Err(ExecutionError::UnknownProfile));
            return;
        };
        let profile_name = RuntimeName::from(affinity.profile().clone());
        let model = RuntimeName::from(affinity.model().clone());
        let replacement_affinity = (may_replace &&
            self.replacement.is_none() &&
            !self.idle.is_empty())
        .then(|| affinity.clone());
        let worker = match self.supervisor.reserve(affinity, requirements) {
            Ok(worker) => worker,
            Err(error) => {
                if let Some(affinity) = replacement_affinity {
                    let job = Job {
                        affinity,
                        requirements,
                        execution,
                    };
                    self.replace_idle(job, error);
                } else {
                    respond(execution.reply, Err(error.into()));
                }
                return;
            },
        };

        let command = profile.command();
        let max_frame_bytes = self.policy.max_frame_bytes;
        let timeout = self.policy.lifecycle_timeout;
        let task = self.tasks.spawn(async move {
            let result = provision(
                command,
                worker,
                profile_name,
                requirements,
                model,
                max_frame_bytes,
                timeout,
            )
            .await;
            Completion::Started { execution, result }
        });
        self.assigned.insert(task.id(), worker);
    }

    fn replace_idle(&mut self, job: Job, admission_error: LifecycleError) {
        if matches!(
            admission_error,
            LifecycleError::WorkerLimit | LifecycleError::GlobalBudget
        ) && let Some(worker) = self
            .idle
            .iter()
            .min_by_key(|(_, idle)| idle.expires_at)
            .map(|(&worker, _)| worker) &&
            let Some(idle) = self.idle.remove(&worker)
        {
            self.retire(worker, idle.session);
            self.replacement = Some(Replacement {
                retiring: worker,
                job,
                admission_error,
            });
        } else {
            respond(job.execution.reply, Err(admission_error.into()));
        }
    }

    fn begin(
        &mut self,
        worker: WorkerId,
        mut session: ProcessSession,
        execution: Execution,
    ) {
        let ticket = match self.supervisor.begin(worker) {
            Ok(ticket) => ticket,
            Err(error) => {
                self.retire(worker, session);
                respond(execution.reply, Err(ExecutionError::State(error)));
                return;
            },
        };

        let timeout = self.policy.execution_timeout;
        let task = self.tasks.spawn(async move {
            let Execution {
                entrypoint,
                input,
                reply,
            } = execution;
            let result = match session
                .execute(entrypoint, input, timeout)
                .await
            {
                Ok(output) => Ok((session, output)),
                Err(error) => Err(stop_after_failure(session, error).await),
            };
            Completion::Executed {
                ticket,
                reply,
                result,
            }
        });
        self.assigned.insert(task.id(), worker);
    }

    fn observe(&mut self, joined: Result<(Id, Completion), JoinError>) {
        let (id, result) = match joined {
            Ok((id, completion)) => (id, Ok(completion)),
            Err(error) => (error.id(), Err(error)),
        };
        let Some(worker) = self.assigned.remove(&id) else {
            self.quarantined = true;
            return;
        };

        match result {
            Ok(Completion::Started { execution, result }) => {
                self.started(worker, execution, result)
            },
            Ok(Completion::Executed {
                ticket,
                reply,
                result,
            }) => {
                self.executed(worker, ticket, reply, result);
            },
            Ok(Completion::Retired(result)) => {
                let released = match result {
                    Ok(()) => self.stopped(worker, true),
                    Err(error) => {
                        let released =
                            self.stopped(worker, error.cessation_confirmed());
                        self.shutdown_error.get_or_insert(error);
                        released
                    },
                };
                self.resume_replacement(worker, released);
            },
            Err(error) => {
                self.quarantine(worker);
                self.shutdown_error
                    .get_or_insert(ExecutionError::TaskLost(error));
                self.resume_replacement(worker, false);
            },
        }
    }

    fn resume_replacement(&mut self, worker: WorkerId, released: bool) {
        if self
            .replacement
            .as_ref()
            .is_some_and(|job| job.retiring == worker) &&
            let Some(Replacement {
                job,
                admission_error,
                ..
            }) = self.replacement.take()
        {
            if released {
                self.admit(job, false);
            } else {
                respond(job.execution.reply, Err(admission_error.into()));
            }
        }
    }

    fn started(
        &mut self,
        worker: WorkerId,
        execution: Execution,
        result: Result<ProcessSession, ExecutionError>,
    ) {
        let session = match result {
            Ok(session) => session,
            Err(error) => {
                self.stopped(worker, error.cessation_confirmed());
                respond(execution.reply, Err(error));
                return;
            },
        };

        if self.closing {
            self.retire(worker, session);
            respond(execution.reply, Err(ExecutionError::Closed));
            return;
        }
        if let Err(error) = self.supervisor.mark_ready(worker) {
            self.retire(worker, session);
            respond(execution.reply, Err(ExecutionError::State(error)));
            return;
        }

        if execution.reply.is_closed() {
            self.warm(worker, session);
        } else {
            self.begin(worker, session, execution);
        }
    }

    fn executed(
        &mut self,
        worker: WorkerId,
        ticket: ExecutionTicket,
        reply: Reply,
        result: Result<(ProcessSession, Output), ExecutionError>,
    ) {
        let settlement = if reply.is_closed() {
            self.supervisor
                .cancel(ticket)
                .and_then(|()| self.supervisor.finish(ticket))
        } else {
            self.supervisor.finish(ticket)
        };
        match (settlement, result) {
            (Ok(allow_result), Ok((session, output))) => {
                if self.closing {
                    self.retire(worker, session);
                } else {
                    self.warm(worker, session);
                }
                if allow_result {
                    respond(reply, Ok(output));
                }
            },
            (Ok(_), Err(error)) => {
                self.stopped(worker, error.cessation_confirmed());
                respond(reply, Err(error));
            },
            (Err(error), Ok((session, _))) => {
                self.retire(worker, session);
                respond(reply, Err(ExecutionError::State(error)));
            },
            (Err(error), Err(failure)) => {
                self.stopped(worker, failure.cessation_confirmed());
                respond(reply, Err(ExecutionError::State(error)));
            },
        }
    }

    fn warm(&mut self, worker: WorkerId, session: ProcessSession) {
        if let Some(expires_at) =
            Instant::now().checked_add(self.policy.idle_timeout)
        {
            self.idle.insert(
                worker,
                IdleWorker {
                    session,
                    expires_at,
                },
            );
        } else {
            self.retire(worker, session);
        }
    }

    fn expire_idle(&mut self) {
        let now = Instant::now();
        let expired: Vec<_> = self
            .idle
            .extract_if(|_, idle| idle.expires_at <= now)
            .collect();
        for (worker, idle) in expired {
            self.retire(worker, idle.session);
        }
    }

    fn retire(&mut self, worker: WorkerId, mut session: ProcessSession) {
        if let Err(error) = self.supervisor.retire(worker) {
            self.shutdown_error
                .get_or_insert(ExecutionError::State(error));
        }

        let timeout = self.policy.lifecycle_timeout;
        let task = self.tasks.spawn(async move {
            let request = session.destroy(timeout).await;
            let result = match session.stop_gracefully(timeout).await {
                Ok(exit) => request
                    .and_then(|()| {
                        if exit.forced {
                            Err(SessionError::ForcedShutdown)
                        } else if exit.status.success() {
                            Ok(())
                        } else {
                            Err(SessionError::UncleanShutdown)
                        }
                    })
                    .map_err(ExecutionError::Worker),
                Err(error) => Err(ExecutionError::UnconfirmedStop(error)),
            };
            Completion::Retired(result)
        });
        self.assigned.insert(task.id(), worker);
    }

    fn stopped(&mut self, worker: WorkerId, confirmed: bool) -> bool {
        if !confirmed {
            self.quarantine(worker);
            return false;
        }
        if let Err(error) = self
            .supervisor
            .retire(worker)
            .and_then(|()| self.supervisor.confirm_terminated(worker))
        {
            self.shutdown_error
                .get_or_insert(ExecutionError::State(error));
            self.quarantine(worker);
            return false;
        }

        true
    }

    fn quarantine(&mut self, worker: WorkerId) {
        self.quarantined = true;
        if let Err(error) = self.supervisor.quarantine(worker) {
            self.shutdown_error
                .get_or_insert(ExecutionError::State(error));
        }
    }

    async fn drain(mut self) -> Result<(), ExecutionError> {
        self.closing = true;
        if let Some(replacement) = self.replacement.take() {
            respond(
                replacement.job.execution.reply,
                Err(ExecutionError::Closed),
            );
        }
        for &worker in self.assigned.values() {
            if let Err(error) = self.supervisor.retire(worker) {
                self.shutdown_error
                    .get_or_insert(ExecutionError::State(error));
            }
        }
        for (worker, idle) in mem::take(&mut self.idle) {
            self.retire(worker, idle.session);
        }

        while let Some(joined) = self.tasks.join_next_with_id().await {
            self.observe(joined);
        }

        if self.quarantined {
            return Err(ExecutionError::QuarantinedWorkers);
        }
        self.shutdown_error.map_or(Ok(()), Err)
    }
}

async fn provision(
    command: Command,
    worker: WorkerId,
    profile: RuntimeName,
    requirements: Requirements,
    model: RuntimeName,
    max_frame_bytes: std::num::NonZeroUsize,
    timeout: Duration,
) -> Result<ProcessSession, ExecutionError> {
    // Async process registration may fail after spawning the underlying child.
    let mut session = ProcessSession::spawn(command, worker, max_frame_bytes)
        .map_err(ExecutionError::UnconfirmedStop)?;

    match session.start(profile, requirements, model, timeout).await {
        Ok(()) => Ok(session),
        Err(error) => Err(stop_after_failure(session, error).await),
    }
}

async fn stop_after_failure(
    mut session: ProcessSession,
    failure: SessionError,
) -> ExecutionError {
    match session.stop().await {
        Ok(()) => ExecutionError::Worker(failure),
        Err(error) => ExecutionError::UnconfirmedStop(error),
    }
}

async fn wait_for_expiry(expires_at: Option<Instant>) {
    if let Some(expires_at) = expires_at {
        sleep_until(expires_at).await;
    } else {
        pending().await
    }
}
