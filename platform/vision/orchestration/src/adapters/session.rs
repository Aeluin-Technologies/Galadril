//! A correlated execution session over one directly supervised process.

use std::collections::BTreeMap;
use std::ffi::OsString;
use std::num::{NonZeroU64, NonZeroUsize};
use std::path::PathBuf;
use std::time::Duration;

use serde_json::{Map, Value};
use thiserror::Error;
use tokio::process::Command;
use tokio::time::Instant;

use crate::process::{Process, ProcessError, ProcessExit};
use crate::wire::{
    AdapterError, Operation, Outcome, Request, Requirements, Response,
    RuntimeName, WireError, WorkerId,
};

/// An operator-configured executable for one local scientific environment.
///
/// The exact environment is supplied explicitly. Local worker profiles must
/// keep their reserved work in the direct process, including its threads.
/// Resources delegated to subprocesses or external executors require a backend
/// with separate termination evidence.
#[derive(Clone)]
pub struct LocalProfile {
    program: PathBuf,
    args: Vec<OsString>,
    environment: BTreeMap<OsString, OsString>,
}

impl LocalProfile {
    /// Configures the absolute executable, exact arguments and allowed
    /// environment.
    ///
    /// The child receives only the explicitly configured environment entries.
    ///
    /// # Errors
    ///
    /// Fails if the executable path is relative or an environment entry is
    /// invalid.
    pub fn new(
        program: PathBuf,
        args: Vec<OsString>,
        environment: BTreeMap<OsString, OsString>,
    ) -> Result<Self, ProfileError> {
        if !program.is_absolute() {
            return Err(ProfileError::RelativeExecutable);
        }
        for (name, value) in &environment {
            let name = name.as_encoded_bytes();
            if name.is_empty() ||
                name.contains(&b'=') ||
                name.contains(&0) ||
                value.as_encoded_bytes().contains(&0)
            {
                return Err(ProfileError::InvalidEnvironment);
            }
        }

        Ok(Self {
            program,
            args,
            environment,
        })
    }

    /// Builds a fresh process command with this executable and exact
    /// environment.
    #[must_use]
    pub fn command(&self) -> Command {
        let mut command = Command::new(&self.program);
        command.args(&self.args).env_clear().envs(&self.environment);

        command
    }
}

/// A rejected local worker profile.
#[derive(Debug, Eq, Error, PartialEq)]
pub enum ProfileError {
    /// The executable path did not identify an absolute path.
    #[error("local worker executable must be an absolute path")]
    RelativeExecutable,
    /// An environment entry could not be passed to the executable.
    #[error("invalid local worker environment entry")]
    InvalidEnvironment,
}

/// A local process exchange or application protocol failure.
#[derive(Debug, Error)]
pub enum SessionError {
    /// The process transport failed.
    #[error(transparent)]
    Process(#[from] ProcessError),
    /// The worker's response did not conform to the correlated protocol.
    #[error(transparent)]
    Protocol(#[from] WireError),
    /// The request could not be encoded locally.
    #[error("could not encode worker request")]
    Encode(#[source] WireError),
    /// The worker reported a stable execution error.
    #[error("worker reported {0:?}")]
    Adapter(AdapterError),
    /// The session could not allocate another request identity.
    #[error("worker session request IDs exhausted")]
    RequestIdsExhausted,
    /// The operation deadline cannot be represented.
    #[error("worker operation deadline is out of range")]
    DeadlineOverflow,
    /// The process required forced termination after graceful shutdown.
    #[error("worker required forced shutdown")]
    ForcedShutdown,
    /// The process exited unsuccessfully after graceful shutdown.
    #[error("worker returned an unsuccessful exit status")]
    UncleanShutdown,
}

impl SessionError {
    /// Returns whether the request failed locally without retiring the link.
    #[must_use]
    pub const fn request_rejected_locally(&self) -> bool {
        matches!(
            self,
            Self::Process(ProcessError::InvalidRequest) |
                Self::Encode(_) |
                Self::DeadlineOverflow
        )
    }
}

pub(crate) struct ProcessLink {
    process: Process,
    next_id: Option<NonZeroU64>,
}

impl ProcessLink {
    pub(crate) fn spawn(
        command: Command,
        max_frame_bytes: NonZeroUsize,
    ) -> Result<Self, SessionError> {
        Ok(Self {
            process: Process::spawn(command, max_frame_bytes)?,
            next_id: Some(NonZeroU64::MIN),
        })
    }

    pub(crate) async fn stop(&mut self) -> Result<(), SessionError> {
        self.process.shutdown().await?;

        Ok(())
    }

    pub(crate) async fn stop_gracefully(
        &mut self,
        timeout: Duration,
    ) -> Result<ProcessExit, SessionError> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(SessionError::DeadlineOverflow)?;
        Ok(self.process.shutdown_gracefully(deadline).await?)
    }

    pub(crate) async fn call(
        &mut self,
        operation: Operation,
        timeout: Duration,
    ) -> Result<Outcome, SessionError> {
        let Some(deadline) = Instant::now().checked_add(timeout) else {
            return Err(SessionError::DeadlineOverflow);
        };
        let Some(id) = self.next_id else {
            self.stop().await?;
            return Err(SessionError::RequestIdsExhausted);
        };
        self.next_id = id.checked_add(1);

        let request = Request::new(id, operation);
        let frame = request.encode().map_err(SessionError::Encode)?;
        let frame = self.process.exchange(frame, deadline).await?;
        let response = Response::decode(&frame)
            .and_then(|response| response.correlate(&request));

        match response {
            Ok(Outcome::Error { code }) => Err(SessionError::Adapter(code)),
            Ok(outcome) => Ok(outcome),
            Err(error) => {
                self.stop().await?;
                Err(error.into())
            },
        }
    }
}

pub(crate) struct ProcessSession {
    link: ProcessLink,
    worker: WorkerId,
}

impl ProcessSession {
    pub(crate) fn spawn(
        command: Command,
        worker: WorkerId,
        max_frame_bytes: NonZeroUsize,
    ) -> Result<Self, SessionError> {
        Ok(Self {
            link: ProcessLink::spawn(command, max_frame_bytes)?,
            worker,
        })
    }

    pub(crate) async fn start(
        &mut self,
        profile: RuntimeName,
        resources: Requirements,
        model: RuntimeName,
        timeout: Duration,
    ) -> Result<(), SessionError> {
        self.ack(
            Operation::Start {
                worker: self.worker,
                profile,
                resources,
            },
            timeout,
        )
        .await?;
        self.ack(
            Operation::Load {
                worker: self.worker,
                model,
            },
            timeout,
        )
        .await
    }

    pub(crate) async fn execute(
        &mut self,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
        timeout: Duration,
    ) -> Result<Map<String, Value>, SessionError> {
        let operation = Operation::Execute {
            worker: self.worker,
            entrypoint,
            input,
        };
        match self.link.call(operation, timeout).await? {
            Outcome::Result { output } => Ok(output),
            _ => Err(WireError::UnexpectedOutcome.into()),
        }
    }

    pub(crate) async fn destroy(
        &mut self,
        timeout: Duration,
    ) -> Result<(), SessionError> {
        self.ack(
            Operation::Destroy {
                worker: self.worker,
            },
            timeout,
        )
        .await
    }

    pub(crate) async fn stop(&mut self) -> Result<(), SessionError> {
        self.link.stop().await
    }

    pub(crate) async fn stop_gracefully(
        &mut self,
        timeout: Duration,
    ) -> Result<ProcessExit, SessionError> {
        self.link.stop_gracefully(timeout).await
    }

    async fn ack(
        &mut self,
        operation: Operation,
        timeout: Duration,
    ) -> Result<(), SessionError> {
        match self.link.call(operation, timeout).await? {
            Outcome::Ack => Ok(()),
            _ => Err(WireError::UnexpectedOutcome.into()),
        }
    }
}
