//! Trusted API orchestration owns fresh POSIX-spawned workers and watchdogs.
use std::ffi::CString;
use std::os::fd::{AsRawFd, OwnedFd};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream as StdUnixStream;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_document_compiler::domain::{MAX_FRAME, MAX_PDF_BYTES};
use nix::errno::Errno;
use nix::spawn::{
    PosixSpawnAttr, PosixSpawnFileActions, PosixSpawnFlags, posix_spawn,
};
use nix::sys::signal::{Signal, killpg};
use nix::sys::wait::{WaitPidFlag, WaitStatus, waitpid};
use nix::unistd::{Pid, getpid, getuid};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::runtime::Handle;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use tokio::task::JoinHandle;

use crate::sandbox_policy::WALL_SECONDS;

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

    fn queue_cleanup(mut self, runtime: &Handle) -> JoinHandle<Result<()>> {
        // Signal promptly even if the blocking pool must queue the reap.
        if self.request_stop().is_err() {
            tracing::warn!(
                event.name = "document_compiler.worker.termination_deferred"
            );
        }
        runtime.spawn_blocking(move || {
            let result = self.cleanup();
            if result.is_err() {
                tracing::error!(
                    event.name = "document_compiler.worker.cleanup_failed"
                );
            }
            result
        })
    }

    fn cleanup(&mut self) -> Result<()> {
        self.request_stop()?;
        if let Some(process) = self.process.as_ref() {
            loop {
                match waitpid(process.pid, None) {
                    Ok(WaitStatus::Exited(..) | WaitStatus::Signaled(..)) |
                    Err(Errno::ECHILD) => {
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

    async fn completed(&mut self) -> Result<()> {
        let process =
            self.process.as_ref().context("Worker already reaped")?;
        loop {
            match waitpid(process.pid, Some(WaitPidFlag::WNOHANG)) {
                Ok(WaitStatus::StillAlive) => {
                    tokio::time::sleep(Duration::from_millis(10)).await
                },
                Ok(WaitStatus::Exited(_, code)) => {
                    self.process = None;
                    ensure!(code == 0, "Worker failed");
                    return Ok(());
                },
                Ok(WaitStatus::Signaled(_, _, _)) => {
                    self.process = None;
                    anyhow::bail!("Worker terminated");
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
    resources: Option<WorkerResources>,
}

impl Running {
    async fn completed(&mut self) -> Result<()> {
        self.resources
            .as_mut()
            .context("Worker resources already transferred")?
            .completed()
            .await
    }

    async fn finish<T>(mut self, result: Result<T>) -> Result<T> {
        let resources = self
            .resources
            .take()
            .context("Worker resources already transferred")?;
        let runtime = Handle::try_current()
            .context("Worker cleanup executor unavailable")?;
        let cleanup = resources
            .queue_cleanup(&runtime)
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
        if let Some(resources) = self.resources.take() &&
            let Ok(runtime) = Handle::try_current()
        {
            // The finalizer retains its worker permit even after cancellation.
            drop(resources.queue_cleanup(&runtime));
        }
    }
}

enum WorkerMode {
    Probe,
    Compile(OwnedSemaphorePermit),
}

/// Only constant arguments and supervisor-owned public paths cross exec.
fn start(
    runtime: &Path,
    state: &Path,
    input: OwnedFd,
    output: OwnedFd,
    mode: WorkerMode,
) -> Result<Running> {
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
    attributes.set_flags(PosixSpawnFlags::POSIX_SPAWN_SETPGROUP)?;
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
    Ok(Running {
        resources: Some(WorkerResources {
            process: Some(WorkerProcess {
                pid,
                stop_requested: false,
            }),
            directory: Some(directory),
            _permit: permit,
        }),
    })
}

async fn compile(
    runtime: &Path,
    state: &Path,
    bytes: &[u8],
    permit: OwnedSemaphorePermit,
) -> Result<Vec<u8>> {
    let (parent_in, child_in) = StdUnixStream::pair()?;
    let (parent_out, child_out) = StdUnixStream::pair()?;
    parent_in.set_nonblocking(true)?;
    parent_out.set_nonblocking(true)?;
    let mut input = tokio::net::UnixStream::from_std(parent_in)?;
    let output = tokio::net::UnixStream::from_std(parent_out)?;
    let mut running = start(
        runtime,
        state,
        child_in.into(),
        child_out.into(),
        WorkerMode::Compile(permit),
    )?;
    let operation = async {
        input.write_all(bytes).await?;
        input.shutdown().await?;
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
    let result =
        tokio::time::timeout(Duration::from_secs(WALL_SECONDS), operation)
            .await
            .context("Worker deadline exceeded")
            .and_then(std::convert::identity);
    running.finish(result).await
}

/// Readiness requires a fresh worker to enforce the actual kernel policy.
async fn probe(runtime: &Path, state: &Path) -> Result<()> {
    let (parent_in, child_in) = StdUnixStream::pair()?;
    let (parent_out, child_out) = StdUnixStream::pair()?;
    parent_out.set_nonblocking(true)?;
    let output = tokio::net::UnixStream::from_std(parent_out)?;
    let mut child = start(
        runtime,
        state,
        child_in.into(),
        child_out.into(),
        WorkerMode::Probe,
    )?;
    drop(parent_in);
    let result = tokio::time::timeout(Duration::from_secs(5), async {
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

    /// Dropping this future requests process-group termination and schedules
    /// reaping and workspace removal on the blocking pool. The worker retains
    /// its capacity slot until cleanup finishes.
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
    fn cancelled_workspace_cleanup_runs_on_the_blocking_pool() -> Result<()> {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .max_blocking_threads(1)
            .build()?;
        runtime.block_on(async {
            let (release, blocker) = std::sync::mpsc::channel();
            let blocked = tokio::task::spawn_blocking(move || blocker.recv());
            let directory = tempfile::tempdir()?;
            let path = directory.path().to_path_buf();
            let permits = Arc::new(Semaphore::new(1));
            let permit = Arc::clone(&permits).try_acquire_owned()?;

            drop(Running {
                resources: Some(WorkerResources {
                    process: None,
                    directory: Some(directory),
                    _permit: Some(permit),
                }),
            });
            let queued = path.exists();
            let unavailable = permits.available_permits() == 0;
            release.send(())?;
            blocked.await??;
            let _slot = tokio::time::timeout(
                Duration::from_secs(5),
                permits.acquire(),
            )
            .await??;
            assert!(queued, "Workspace cleanup blocked the async executor");
            assert!(unavailable, "Cancelled work released its slot early");
            assert!(!path.exists(), "Releasing the slot left a workspace");
            Ok(())
        })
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
