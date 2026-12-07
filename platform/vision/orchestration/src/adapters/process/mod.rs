//! Supervised, bounded, stateless framing for a trusted subprocess.

use std::num::NonZeroUsize;
use std::process::{ExitStatus, Stdio};
use std::{io, str};

use thiserror::Error;
use tokio::io::{
    AsyncBufRead, AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader,
};
use tokio::process::{Child, ChildStdin, Command};
use tokio::runtime::{Handle, TryCurrentError};
use tokio::sync::{mpsc, oneshot};
use tokio::task::{JoinError, JoinHandle};
use tokio::time::{Instant, sleep_until, timeout_at};

/// Failures at the direct child and byte framing boundary.
///
/// Cleanup failures leave the child's exit unconfirmed. The application must
/// retain its resource reservation until it obtains independent confirmation.
#[derive(Debug, Error)]
pub enum ProcessError {
    /// No Tokio runtime owned the attempted process launch.
    #[error("process launch requires a Tokio runtime")]
    NoRuntime(#[source] TryCurrentError),
    /// The operating system rejected the configured child launch.
    #[error("could not launch worker process")]
    Spawn(#[source] io::Error),
    /// The configured piped standard streams were unavailable.
    #[error("worker pipes were unavailable")]
    MissingPipes,
    /// The reaped process can no longer exchange frames.
    #[error("worker process is closed")]
    Closed,
    /// The outgoing bytes did not meet the frame bound or encoding.
    #[error("invalid request frame")]
    InvalidRequest,
    /// The incoming bytes did not meet the frame bound or encoding.
    #[error("invalid response frame")]
    InvalidResponse,
    /// The worker closed stdout before completing a response frame.
    #[error("incomplete response frame")]
    IncompleteResponse,
    /// The deadline elapsed before receiving a complete response.
    #[error("worker exchange deadline elapsed")]
    Deadline,
    /// An exchange failed while writing to or reading from the worker.
    #[error("worker exchange failed")]
    Exchange(#[source] io::Error),
    /// Stopping or waiting for the child failed.
    #[error("could not confirm worker process exit")]
    Reap(#[source] io::Error),
    /// The supervisor task failed or was externally stopped.
    #[error("worker supervisor exited unexpectedly")]
    Supervisor(#[source] JoinError),
    /// A previous cleanup attempt ended without confirming the child's exit.
    #[error("worker process exit is unconfirmed")]
    UnconfirmedExit,
}

struct Pending {
    frame: Vec<u8>,
    deadline: Instant,
    reply: oneshot::Sender<Result<Vec<u8>, ProcessError>>,
}

enum Control {
    Exchange(Pending),
    CloseInput(Instant),
}

#[derive(Clone, Copy)]
pub(crate) struct ProcessExit {
    pub(crate) status: ExitStatus,
    pub(crate) forced: bool,
}

/// Exclusive handle to one trusted worker running over its standard streams.
///
/// The process consumes one UTF-8 frame per request and writes one reply.
/// Each frame ends in LF, which is excluded from the payload byte limit.
/// Standard error is inherited. Any output on stdout must belong to the
/// protocol. The caller validates the contents and correlates each response.
///
/// One Tokio task owns the child. An abandoned active exchange or handle
/// requests retirement, which kills and joins the direct child. Call
/// [`shutdown`](Self::shutdown) to obtain the exit status before reclaiming
/// resources. The status only covers the direct child. Any resources in
/// descendant processes or in remote executors need their own lifetime proof.
pub struct Process {
    requests: Option<mpsc::Sender<Control>>,
    owner: Option<JoinHandle<io::Result<ProcessExit>>>,
    exit: Option<ProcessExit>,
    max_frame_bytes: NonZeroUsize,
}

impl Process {
    /// Launches a trusted program with piped standard input and output.
    ///
    /// The caller sets program, arguments and environment and uses a Tokio
    /// runtime with I/O and time enabled. Spawn does not verify application
    /// readiness. Use the first protocol exchange for a readiness check.
    ///
    /// # Errors
    ///
    /// Returns an error if no Tokio runtime is active or the child cannot be
    /// launched with the configured pipes.
    pub fn spawn(
        mut command: Command,
        max_frame_bytes: NonZeroUsize,
    ) -> Result<Self, ProcessError> {
        let runtime =
            Handle::try_current().map_err(ProcessError::NoRuntime)?;
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true)
            .spawn()
            .map_err(ProcessError::Spawn)?;
        let (stdin, stdout) = child
            .stdin
            .take()
            .zip(child.stdout.take())
            .ok_or(ProcessError::MissingPipes)?;

        let (requests, receiver) = mpsc::channel(1);
        let owner = runtime.spawn(supervise(
            child,
            stdin,
            BufReader::new(stdout),
            receiver,
            max_frame_bytes,
        ));

        Ok(Self {
            requests: Some(requests),
            owner: Some(owner),
            exit: None,
            max_frame_bytes,
        })
    }

    /// Sends one delimiter-free frame and returns its response without the
    /// delimiter.
    ///
    /// If this future is dropped while there is an active exchange, the
    /// supervisor retires the worker. Obtain confirmed exit via
    /// [`shutdown`](Self::shutdown) before releasing the worker's resources.
    ///
    /// # Errors
    ///
    /// Invalid requests are rejected before reaching the worker. A deadline,
    /// I/O failure, truncated reply or invalid response retires the worker.
    /// An error from cleanup takes precedence when exit cannot be confirmed.
    pub async fn exchange(
        &mut self,
        mut frame: Vec<u8>,
        deadline: Instant,
    ) -> Result<Vec<u8>, ProcessError> {
        let Some(requests) = &self.requests else {
            self.shutdown().await?;
            return Err(ProcessError::Closed);
        };
        if !valid_payload(&frame, self.max_frame_bytes) ||
            frame.contains(&b'\n')
        {
            return Err(ProcessError::InvalidRequest);
        }

        frame.push(b'\n');
        let (reply, response) = oneshot::channel();
        if requests
            .try_send(Control::Exchange(Pending {
                frame,
                deadline,
                reply,
            }))
            .is_err()
        {
            self.shutdown().await?;
            return Err(ProcessError::Closed);
        }

        match response.await {
            Ok(Ok(response)) => Ok(response),
            outcome => {
                self.shutdown().await?;
                outcome.unwrap_or(Err(ProcessError::Closed))
            },
        }
    }

    /// Retires the process and waits for the operating system to report its
    /// exit.
    ///
    /// This operation can be resumed if the waiting future is dropped. A
    /// confirmed status is cached for subsequent calls. To drain scientific
    /// work gracefully, finish the relevant protocol exchanges before
    /// shutdown.
    ///
    /// # Errors
    ///
    /// A supervisor or operating system error leaves exit unconfirmed.
    pub async fn shutdown(&mut self) -> Result<ExitStatus, ProcessError> {
        self.requests = None;
        Ok(self.join().await?.status)
    }

    pub(crate) async fn shutdown_gracefully(
        &mut self,
        deadline: Instant,
    ) -> Result<ProcessExit, ProcessError> {
        if let Some(requests) = self.requests.take() {
            // A full queue belongs to an abandoned exchange, which already
            // causes forced retirement. Both paths still join below.
            drop(requests.try_send(Control::CloseInput(deadline)));
        }

        self.join().await
    }

    async fn join(&mut self) -> Result<ProcessExit, ProcessError> {
        if let Some(exit) = self.exit {
            return Ok(exit);
        }

        let owner =
            self.owner.as_mut().ok_or(ProcessError::UnconfirmedExit)?;
        let joined = owner.await;
        self.owner = None;

        let exit = joined
            .map_err(ProcessError::Supervisor)?
            .map_err(ProcessError::Reap)?;
        self.exit = Some(exit);

        Ok(exit)
    }
}

async fn supervise(
    mut child: Child,
    mut stdin: ChildStdin,
    mut stdout: impl AsyncBufRead + Unpin,
    mut requests: mpsc::Receiver<Control>,
    max_frame_bytes: NonZeroUsize,
) -> io::Result<ProcessExit> {
    loop {
        let pending = tokio::select! {
            pending = requests.recv() => pending,
            exit = child.wait() => return exit.map(|status| ProcessExit { status, forced: false }),
        };
        let Pending {
            frame,
            deadline,
            mut reply,
        } = match pending {
            Some(Control::Exchange(exchange)) => exchange,
            Some(Control::CloseInput(deadline)) => {
                drop(stdin);
                return match timeout_at(deadline, child.wait()).await {
                    Ok(exit) => exit.map(|status| ProcessExit {
                        status,
                        forced: false,
                    }),
                    Err(_) => force_exit(child).await,
                };
            },
            None => break,
        };

        let result = tokio::select! {
            biased;
            () = reply.closed() => break,
            () = sleep_until(deadline) => Err(ProcessError::Deadline),
            result = exchange_frame(&mut stdin, &mut stdout, &frame, max_frame_bytes) => result,
        };
        let failed = result.is_err();
        if reply.send(result).is_err() || failed {
            break;
        }
    }

    force_exit(child).await
}

async fn force_exit(mut child: Child) -> io::Result<ProcessExit> {
    child.start_kill()?;
    let status = child.wait().await?;

    Ok(ProcessExit {
        status,
        forced: true,
    })
}

async fn exchange_frame(
    stdin: &mut ChildStdin,
    stdout: &mut (impl AsyncBufRead + Unpin),
    frame: &[u8],
    max_frame_bytes: NonZeroUsize,
) -> Result<Vec<u8>, ProcessError> {
    stdin
        .write_all(frame)
        .await
        .map_err(ProcessError::Exchange)?;

    read_frame(stdout, max_frame_bytes).await
}

async fn read_frame(
    stdout: &mut (impl AsyncBufRead + Unpin),
    max_frame_bytes: NonZeroUsize,
) -> Result<Vec<u8>, ProcessError> {
    let bound = max_frame_bytes.get().saturating_add(1);
    let mut limited = stdout.take(u64::try_from(bound).unwrap_or(u64::MAX));
    let mut frame = Vec::new();
    limited
        .read_until(b'\n', &mut frame)
        .await
        .map_err(ProcessError::Exchange)?;

    let delimited = frame.last() == Some(&b'\n');
    if !delimited {
        return Err(if frame.len() > max_frame_bytes.get() {
            ProcessError::InvalidResponse
        } else {
            ProcessError::IncompleteResponse
        });
    }

    frame.truncate(frame.len().saturating_sub(1));
    if !valid_payload(&frame, max_frame_bytes) {
        return Err(ProcessError::InvalidResponse);
    }

    Ok(frame)
}

fn valid_payload(frame: &[u8], max_frame_bytes: NonZeroUsize) -> bool {
    !frame.is_empty() &&
        frame.len() <= max_frame_bytes.get() &&
        str::from_utf8(frame).is_ok()
}

#[cfg(test)]
#[path = "../../../tests/unit/worker/process.rs"]
mod tests;
