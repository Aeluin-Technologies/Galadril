//! Trusted API orchestration owns fresh POSIX-spawned workers and watchdogs.
use std::ffi::CString;
use std::os::fd::{AsRawFd, OwnedFd};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{Receiver, RecvTimeoutError, SyncSender, sync_channel};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_document_compiler::domain::{MAX_FRAME, MAX_PDF_BYTES};
use galadril_native::workspace::WALL_SECONDS;
use nix::errno::Errno;
use nix::spawn::{
    PosixSpawnAttr, PosixSpawnFileActions, PosixSpawnFlags, posix_spawn,
};
use nix::sys::signal::{SigSet, Signal, killpg};
use nix::sys::wait::{WaitPidFlag, WaitStatus, waitpid};
use nix::unistd::{Pid, getpid, getuid};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::{OwnedSemaphorePermit, Semaphore, oneshot};
use tokio::task::JoinHandle;
use tokio::time::{Instant, timeout_at};

struct WorkerProcess {
    pid: Pid,
    stop_requested: bool,
}

struct WorkerResources {
    process: Option<WorkerProcess>,
    directory: Option<tempfile::TempDir>,
    _permit: Option<OwnedSemaphorePermit>,
}
impl WorkerResources {
    fn request_stop(&mut self) -> Result<()> {
        if let Some(process) = self.process.as_mut() &&
            !process.stop_requested
        {
            match killpg(process.pid, Signal::SIGKILL) {
                Ok(()) | Err(Errno::ESRCH) => process.stop_requested = true,
                Err(error) => return Err(error.into()),
            };
        }
        Ok(())
    }

    fn quarantine(&mut self) {
        if let Some(permit) = self._permit.take() {
            permit.forget();
        }
        if let Some(directory) = self.directory.take() {
            drop(directory.keep());
        }
        tracing::error!(event.name = "document_compiler.worker.quarantined");
    }

    fn cleanup(&mut self) -> Result<()> {
        self.try_cleanup().inspect_err(|_| self.quarantine())
    }

    fn try_cleanup(&mut self) -> Result<()> {
        self.request_stop()?;
        if let Some(process) = self.process.as_ref() {
            loop {
                match waitpid(process.pid, None) {
                    Ok(WaitStatus::Exited(..) | WaitStatus::Signaled(..)) => {
                        self.process = None;
                        break;
                    },
                    Ok(_) | Err(Errno::EINTR) => {},
                    Err(error) => return Err(error.into()),
                }
            }
        }
        if let Some(directory) = self.directory.take() {
            directory.close()?;
        }
        Ok(())
    }

    fn wait_for_exit(&mut self, commands: &Receiver<()>) -> Result<()> {
        let process =
            self.process.as_ref().context("Worker already reaped")?;
        loop {
            match waitpid(process.pid, Some(WaitPidFlag::WNOHANG)) {
                Ok(WaitStatus::StillAlive) => {
                    if matches!(
                        commands.recv_timeout(Duration::from_millis(10)),
                        Err(RecvTimeoutError::Disconnected)
                    ) {
                        anyhow::bail!("Worker cancelled");
                    }
                },
                Ok(WaitStatus::Exited(_, code)) => {
                    self.process = None;
                    ensure!(code == 0, "Worker failed");
                    return Ok(());
                },
                Ok(WaitStatus::Signaled(..)) => {
                    self.process = None;
                    anyhow::bail!("Worker terminated");
                },
                Err(Errno::ECHILD) => {
                    self.process = None;
                    self.quarantine();
                    anyhow::bail!("Worker already reaped");
                },
                Ok(_) | Err(Errno::EINTR) => {},
                Err(error) => return Err(error.into()),
            }
        }
    }
}
impl Drop for WorkerResources {
    fn drop(&mut self) {
        if self.cleanup().is_err() {
            tracing::error!(
                event.name = "document_compiler.worker.cleanup_failed"
            );
        }
    }
}

struct Running {
    // One message requests exit status; closing the channel requests
    // teardown.
    commands: Option<SyncSender<()>>,
    exited: Option<oneshot::Receiver<Result<()>>>,
    owner: JoinHandle<Result<()>>,
}

impl Running {
    async fn spawn(
        create: impl FnOnce() -> Result<WorkerResources> + Send + 'static,
    ) -> Result<Self> {
        let (commands, requests) = sync_channel(1);
        let (ready, started) = oneshot::channel();
        let (exited, exit) = oneshot::channel();
        let owner = tokio::task::spawn_blocking(move || {
            if ready.is_closed() {
                return Ok(());
            }

            // Linux parent-death signaling follows the thread that called
            // spawn. Keep that thread alive and in control until
            // reaping and cleanup.
            let mut resources = match create() {
                Ok(resources) => resources,
                Err(error) => {
                    drop(ready.send(Err(error)));
                    return Ok(());
                },
            };
            if ready.send(Ok(())).is_ok() && requests.recv().is_ok() {
                drop(exited.send(resources.wait_for_exit(&requests)));
                while requests.recv().is_ok() {}
            }

            resources.cleanup().inspect_err(|_| {
                tracing::error!(
                    event.name = "document_compiler.worker.cleanup_failed"
                );
            })
        });
        let running = Self {
            commands: Some(commands),
            exited: Some(exit),
            owner,
        };
        started.await.context("Worker startup task failed")??;
        Ok(running)
    }

    async fn completed(&mut self) -> Result<()> {
        let exited = self
            .exited
            .take()
            .context("Worker exit already requested")?;
        self.commands
            .as_ref()
            .context("Worker already closing")?
            .try_send(())
            .context("Worker wait request failed")?;
        exited.await.context("Worker exit task failed")?
    }

    async fn finish<T>(mut self, result: Result<T>) -> Result<T> {
        drop(self.commands.take());
        let cleanup = (&mut self.owner)
            .await
            .inspect_err(|_| {
                tracing::error!(
                    event.name =
                        "document_compiler.worker.cleanup_task_failed"
                );
            })
            .context("Worker cleanup task failed")
            .and_then(std::convert::identity);
        result.and_then(|value| cleanup.map(|()| value))
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        drop(self.commands.take());
        // Aborting a queued task prevents startup. A running blocking owner
        // instead observes the closed command channel and cleans up.
        self.owner.abort();
    }
}

enum WorkerMode {
    Probe,
    Compile(OwnedSemaphorePermit),
}

/// Only constant arguments and supervisor-owned public paths cross exec.
fn spawn_worker(
    runtime: &Path,
    state: &Path,
    input: OwnedFd,
    output: OwnedFd,
    mode: WorkerMode,
) -> Result<WorkerResources> {
    let directory = tempfile::Builder::new()
        .prefix("job-")
        .rand_bytes(16)
        .tempdir_in(state)?;
    std::fs::set_permissions(
        directory.path(),
        std::fs::Permissions::from_mode(0o700),
    )?;
    let executable = runtime.join("compiler-worker");
    let mut actions = PosixSpawnFileActions::init()?;
    actions.add_dup2(input.as_raw_fd(), 0)?;
    actions.add_dup2(output.as_raw_fd(), 1)?;
    let stderr = std::fs::File::open("/dev/null")?;
    actions.add_dup2(stderr.as_raw_fd(), 2)?;
    let mut attributes = PosixSpawnAttr::init()?;
    attributes.set_pgroup(Pid::from_raw(0))?;
    attributes.set_sigmask(&SigSet::empty())?;
    attributes.set_sigdefault(&SigSet::all())?;
    attributes.set_flags(
        PosixSpawnFlags::POSIX_SPAWN_SETPGROUP |
            PosixSpawnFlags::POSIX_SPAWN_SETSIGMASK |
            PosixSpawnFlags::POSIX_SPAWN_SETSIGDEF,
    )?;
    let mut arguments =
        vec![CString::new(executable.as_os_str().as_encoded_bytes())?];
    let permit = match mode {
        WorkerMode::Probe => {
            arguments.push(CString::new("--probe")?);
            None
        },
        WorkerMode::Compile(permit) => Some(permit),
    };
    let triple = match std::env::consts::ARCH {
        "x86_64" => "x86_64-linux-gnu",
        "aarch64" => "aarch64-linux-gnu",
        _ => anyhow::bail!("Unsupported worker architecture"),
    };
    let environment = [
        CString::new("PATH=/")?,
        CString::new("LANG=C.UTF-8")?,
        CString::new("TECTONIC_UNTRUSTED_MODE=1")?,
        CString::new("SOURCE_DATE_EPOCH=0")?,
        CString::new(format!("DOCUMENT_COMPILER_PARENT_PID={}", getpid()))?,
        CString::new(format!(
            "DOCUMENT_COMPILER_WORKER_ROOTFS={}",
            runtime.display()
        ))?,
        CString::new(format!(
            "DOCUMENT_COMPILER_WORKSPACE={}",
            directory.path().display()
        ))?,
        CString::new(format!("TMPDIR={}", directory.path().display()))?,
        CString::new(format!("HOME={}", directory.path().display()))?,
        CString::new(format!(
            "LD_LIBRARY_PATH={}/usr/lib/{triple}:{}/lib/{triple}",
            runtime.display(),
            runtime.display()
        ))?,
    ];
    let pid = posix_spawn(
        &executable,
        &actions,
        &attributes,
        &arguments,
        &environment,
    )?;
    // Release the parent copies of the child socket endpoints after spawn.
    drop((input, output));
    Ok(WorkerResources {
        process: Some(WorkerProcess {
            pid,
            stop_requested: false,
        }),
        directory: Some(directory),
        _permit: permit,
    })
}

async fn start(
    runtime: &Path,
    state: &Path,
    input: OwnedFd,
    output: OwnedFd,
    mode: WorkerMode,
) -> Result<Running> {
    let runtime = runtime.to_path_buf();
    let state = state.to_path_buf();
    Running::spawn(move || spawn_worker(&runtime, &state, input, output, mode))
        .await
}

async fn compile(
    runtime: &Path,
    state: &Path,
    bytes: &[u8],
    permit: OwnedSemaphorePermit,
) -> Result<Vec<u8>> {
    let (mut input, child_in) = tokio::net::unix::pipe::pipe()?;
    let (child_out, output) = tokio::net::unix::pipe::pipe()?;
    let deadline = Instant::now() + Duration::from_secs(WALL_SECONDS);
    let mut running = timeout_at(
        deadline,
        start(
            runtime,
            state,
            child_in.into_blocking_fd()?,
            child_out.into_blocking_fd()?,
            WorkerMode::Compile(permit),
        ),
    )
    .await
    .context("Worker deadline exceeded")??;
    let operation = async {
        input.write_all(bytes).await?;
        drop(input);
        let mut pdf = Vec::new();
        output
            .take((MAX_PDF_BYTES + 1) as u64)
            .read_to_end(&mut pdf)
            .await?;
        ensure!(
            pdf.starts_with(b"%PDF-") && pdf.len() <= MAX_PDF_BYTES,
            "Worker failed"
        );
        running.completed().await?;
        Ok::<_, anyhow::Error>(pdf)
    };
    let result = timeout_at(deadline, operation)
        .await
        .context("Worker deadline exceeded")
        .and_then(std::convert::identity);
    running.finish(result).await
}

/// Readiness requires a fresh worker to enforce the actual kernel policy.
async fn probe(runtime: &Path, state: &Path) -> Result<()> {
    let (parent_in, child_in) = tokio::net::unix::pipe::pipe()?;
    let (child_out, output) = tokio::net::unix::pipe::pipe()?;
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut child = timeout_at(
        deadline,
        start(
            runtime,
            state,
            child_in.into_blocking_fd()?,
            child_out.into_blocking_fd()?,
            WorkerMode::Probe,
        ),
    )
    .await
    .context("Worker probe deadline exceeded")??;
    drop(parent_in);
    let result = timeout_at(deadline, async {
        let mut bytes = Vec::new();
        output.take(64).read_to_end(&mut bytes).await?;
        child.completed().await?;
        ensure!(bytes == b"ready\n", "Worker policy unavailable");
        Ok::<_, anyhow::Error>(())
    })
    .await
    .context("Worker probe deadline exceeded")
    .and_then(std::convert::identity);
    child.finish(result).await
}

/// Shares the API runtime while workers receive only public paths and project
/// bytes.
pub struct Supervisor {
    runtime: PathBuf,
    state: PathBuf,
    permits: Arc<Semaphore>,
}

impl Supervisor {
    /// Probes mandatory kernel restrictions before the API can become ready.
    ///
    /// # Errors
    ///
    /// Rejects an unexpected runtime user, overlapping worker directories,
    /// and failed or timed-out readiness probes. Propagates directory errors.
    pub async fn new(
        runtime: impl AsRef<Path>,
        state: impl AsRef<Path>,
    ) -> Result<Self> {
        ensure!(
            getuid().as_raw() == 1000,
            "Supervisor must run as the dedicated unprivileged user"
        );
        let runtime = std::fs::canonicalize(runtime)?;
        std::fs::create_dir_all(state.as_ref())?;
        let state = std::fs::canonicalize(state)?;
        ensure!(
            !runtime.starts_with(&state) && !state.starts_with(&runtime),
            "Worker resources must be disjoint"
        );
        std::fs::set_permissions(
            &state,
            std::fs::Permissions::from_mode(0o700),
        )?;
        probe(&runtime, &state).await?;
        tracing::info!(event.name = "document_compiler.sandbox.ready");
        Ok(Self {
            runtime,
            state,
            permits: Arc::new(Semaphore::new(2)),
        })
    }

    /// The deadline covers worker startup and protocol execution. A bounded
    /// blocking task owns the process and workspace for the full execution.
    /// Dropping the future cancels queued startup or signals the running
    /// owner to terminate and reap the process group before releasing its
    /// slot.
    ///
    /// # Errors
    ///
    /// Rejects an empty or oversized frame and requests above the active
    /// worker limit. Reports worker startup, protocol, deadline, and cleanup
    /// failures.
    pub async fn compile(&self, bytes: &[u8]) -> Result<Vec<u8>> {
        ensure!(
            !bytes.is_empty() && bytes.len() <= MAX_FRAME,
            "Worker request exceeds limit"
        );
        let permit = Arc::clone(&self.permits)
            .try_acquire_owned()
            .context("Worker capacity exhausted")?;
        compile(&self.runtime, &self.state, bytes, permit).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dropping_a_queued_startup_prevents_worker_creation() -> Result<()> {
        use std::future::poll_fn;
        use std::task::Poll;

        let runtime = blocking_runtime()?;
        let (entered, busy) = oneshot::channel();
        let (release, blocker) = sync_channel(0);
        let blocked = runtime.spawn_blocking(move || {
            notify(entered, ())?;
            Ok::<_, anyhow::Error>(blocker.recv()?)
        });
        runtime.block_on(busy)?;
        let permits = Arc::new(Semaphore::new(1));
        let permit = Arc::clone(&permits).try_acquire_owned()?;
        let (spawned, mut launch) = oneshot::channel();
        let mut startup = Box::pin(Running::spawn(move || {
            notify(spawned, ())?;
            Ok(WorkerResources {
                process: None,
                directory: None,
                _permit: Some(permit),
            })
        }));

        let pending = runtime.block_on(poll_fn(|context| {
            Poll::Ready(startup.as_mut().poll(context).is_pending())
        }));
        let occupied = permits.available_permits() == 0;
        drop(startup);
        release.send(())?;
        runtime.block_on(async {
            blocked.await??;
            let _slot = tokio::time::timeout(
                Duration::from_secs(5),
                permits.acquire(),
            )
            .await??;
            Ok::<_, anyhow::Error>(())
        })?;

        assert!(pending, "Startup waited for the blocked pool");
        assert!(occupied, "Queued work lost its capacity slot");
        assert!(matches!(
            launch.try_recv(),
            Err(oneshot::error::TryRecvError::Closed)
        ));
        Ok(())
    }

    #[test]
    fn dropping_a_running_startup_keeps_the_slot_through_cleanup() -> Result<()>
    {
        let runtime = blocking_runtime()?;
        let permits = Arc::new(Semaphore::new(1));
        let permit = Arc::clone(&permits).try_acquire_owned()?;
        let workspace = tempfile::tempdir()?;
        let path = workspace.path().to_path_buf();
        let (entered, starting) = oneshot::channel();
        let (release, blocker) = sync_channel(0);
        let mut startup = Box::pin(Running::spawn(move || {
            notify(entered, ())?;
            blocker.recv()?;
            Ok(WorkerResources {
                process: None,
                directory: Some(workspace),
                _permit: Some(permit),
            })
        }));

        runtime.block_on(async {
            tokio::select! {
                result = &mut startup => {
                    drop(result?);
                    anyhow::bail!("Blocked worker unexpectedly started")
                },
                result = starting => Ok(result?),
            }
        })?;
        drop(startup);

        let workspace_retained = path.exists();
        let slot_retained = permits.available_permits() == 0;
        release.send(())?;
        runtime.block_on(async {
            let _slot = tokio::time::timeout(
                Duration::from_secs(5),
                permits.acquire(),
            )
            .await??;
            Ok::<_, anyhow::Error>(())
        })?;

        assert!(workspace_retained && slot_retained);
        assert!(!path.exists(), "Releasing the slot left a workspace");
        Ok(())
    }

    #[test]
    fn owner_thread_remains_alive_past_the_idle_thread_limit() -> Result<()> {
        use std::cell::RefCell;

        struct ReportThreadExit(Option<oneshot::Sender<()>>);

        impl Drop for ReportThreadExit {
            fn drop(&mut self) {
                if let Some(exit) = self.0.take() {
                    let _observer_may_have_closed = exit.send(());
                }
            }
        }

        thread_local! {
            static THREAD_EXIT: RefCell<Option<ReportThreadExit>> = const { RefCell::new(None) };
        }

        let runtime = blocking_runtime()?;
        let (thread_exit, mut exited) = oneshot::channel();
        let workspace = tempfile::tempdir()?;
        let path = workspace.path().to_path_buf();
        let running = runtime.block_on(Running::spawn(move || {
            THREAD_EXIT.set(Some(ReportThreadExit(Some(thread_exit))));
            Ok(WorkerResources {
                process: None,
                directory: Some(workspace),
                _permit: None,
            })
        }))?;

        // The worker still owns its creator after ten pool idle intervals.
        assert!(
            runtime
                .block_on(async {
                    tokio::time::timeout(
                        Duration::from_millis(50),
                        &mut exited,
                    )
                    .await
                })
                .is_err()
        );
        assert!(path.exists());
        drop(running);

        runtime.block_on(async {
            tokio::time::timeout(Duration::from_secs(5), exited).await??;
            Ok::<_, anyhow::Error>(())
        })?;
        assert!(!path.exists());
        Ok(())
    }

    #[tokio::test]
    async fn cancelling_a_worker_wait_reaps_the_process_before_releasing_capacity()
    -> Result<()> {
        use std::future::poll_fn;
        use std::task::Poll;

        let workspace = tempfile::tempdir()?;
        let path = workspace.path().to_path_buf();
        let permits = Arc::new(Semaphore::new(1));
        let permit = Arc::clone(&permits).try_acquire_owned()?;
        let (child_started, child_pid) = oneshot::channel();
        let mut running = Running::spawn(move || {
            let mut attributes = PosixSpawnAttr::init()?;
            attributes.set_pgroup(Pid::from_raw(0))?;
            attributes.set_flags(PosixSpawnFlags::POSIX_SPAWN_SETPGROUP)?;
            let executable = Path::new("/bin/sleep");
            let arguments = [CString::new("/bin/sleep")?, CString::new("60")?];
            let environment: [CString; 0] = [];
            let pid = posix_spawn(
                executable,
                &PosixSpawnFileActions::init()?,
                &attributes,
                &arguments,
                &environment,
            )?;
            let resources = WorkerResources {
                process: Some(WorkerProcess {
                    pid,
                    stop_requested: false,
                }),
                directory: Some(workspace),
                _permit: Some(permit),
            };
            notify(child_started, pid)?;
            Ok(resources)
        })
        .await?;
        let pid = child_pid.await?;

        {
            let mut completion = Box::pin(running.completed());
            assert!(
                poll_fn(|context| {
                    Poll::Ready(completion.as_mut().poll(context).is_pending())
                })
                .await
            );
        }
        drop(running);

        let _slot =
            tokio::time::timeout(Duration::from_secs(5), permits.acquire())
                .await??;
        assert!(matches!(
            waitpid(pid, Some(WaitPidFlag::WNOHANG)),
            Err(Errno::ECHILD)
        ));
        assert!(!path.exists());
        Ok(())
    }

    #[test]
    fn runtime_shutdown_closes_the_worker_and_releases_capacity() -> Result<()>
    {
        let runtime = blocking_runtime()?;
        let permits = Arc::new(Semaphore::new(1));
        let permit = Arc::clone(&permits).try_acquire_owned()?;
        let workspace = tempfile::tempdir()?;
        let path = workspace.path().to_path_buf();
        let running = runtime.block_on(Running::spawn(move || {
            Ok(WorkerResources {
                process: None,
                directory: Some(workspace),
                _permit: Some(permit),
            })
        }))?;
        let (entered, waiting) = oneshot::channel();
        let task = runtime.spawn(async move {
            let _running = running;
            if entered.send(()).is_ok() {
                std::future::pending::<()>().await;
            }
        });
        runtime.block_on(waiting)?;

        let (shutdown, stopped) = sync_channel(0);
        let teardown = std::thread::Builder::new().spawn(move || {
            drop(runtime);
            shutdown.send(())
        })?;
        stopped.recv_timeout(Duration::from_secs(5))?;
        teardown
            .join()
            .map_err(|_| anyhow::anyhow!("Runtime shutdown failed"))??;

        assert!(task.is_finished());
        assert_eq!(permits.available_permits(), 1);
        assert!(!path.exists());
        Ok(())
    }

    fn notify<T>(sender: oneshot::Sender<T>, value: T) -> Result<()> {
        sender
            .send(value)
            .map_err(|_| anyhow::anyhow!("Test observer closed"))
    }

    fn blocking_runtime() -> Result<tokio::runtime::Runtime> {
        Ok(tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .max_blocking_threads(1)
            .thread_keep_alive(Duration::from_millis(5))
            .build()?)
    }

    fn unavailable() -> Supervisor {
        Supervisor {
            runtime: PathBuf::from("/missing-runtime"),
            state: PathBuf::from("/missing-state"),
            permits: Arc::new(Semaphore::new(2)),
        }
    }

    #[tokio::test]
    async fn oversized_input_is_rejected_before_starting_a_process()
    -> Result<()> {
        let supervisor = unavailable();
        let error = supervisor
            .compile(&vec![0; MAX_FRAME + 1])
            .await
            .err()
            .context("Oversized request was accepted")?;
        assert!(error.to_string().contains("exceeds limit"));
        assert_eq!(supervisor.permits.available_permits(), 2);
        Ok(())
    }

    #[tokio::test]
    async fn saturated_supervisor_rejects_work_without_spawning() -> Result<()>
    {
        let supervisor = unavailable();
        let _first = supervisor.permits.acquire().await?;
        let _second = supervisor.permits.acquire().await?;
        let error = supervisor
            .compile(b"{}")
            .await
            .err()
            .context("Unbounded work was accepted")?;
        assert!(error.to_string().contains("capacity"));
        Ok(())
    }

    #[tokio::test]
    async fn spawn_failure_releases_capacity_and_removes_workspace()
    -> Result<()> {
        let state = tempfile::tempdir()?;
        let supervisor = Supervisor {
            runtime: PathBuf::from("/missing-runtime"),
            state: state.path().to_path_buf(),
            permits: Arc::new(Semaphore::new(2)),
        };
        assert!(supervisor.compile(b"{}").await.is_err());
        assert_eq!(supervisor.permits.available_permits(), 2);
        assert!(std::fs::read_dir(state.path())?.next().is_none());
        Ok(())
    }
}
