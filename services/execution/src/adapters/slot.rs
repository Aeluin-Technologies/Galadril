//! Single-flight container supervisor. Kubernetes or Docker creates the
//! cgroup and private PID namespace. No cgroup writes or cluster credentials.
use std::collections::BTreeMap;
use std::fs::{File, Permissions, read_dir, read_to_string};
use std::os::fd::AsRawFd;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_execution_protocol::MAX_RPC;
use nix::sys::statfs::{TMPFS_MAGIC, statfs};
use nix::sys::statvfs::{FsFlags, fstatvfs};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{UnixListener, UnixStream};
use tokio::process::Command;
use tokio::time::timeout;

use super::journal::read;
use super::local::{Dispatch, receive, send};
use crate::domain::{Profile, Slot, Termination};

const SCRATCH: &str = "/scratch";
const SOCKET: &str = "/run/slot/worker.sock";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Runtime {
    slot: Slot,
    program: PathBuf,
    launcher_sha256: Option<[u8; 32]>,
    args: Vec<String>,
    environment: BTreeMap<String, String>,
    wall_seconds: u64,
    output_limit: usize,
}

/// Verify the only visible cgroup member is this container's supervisor.
fn exclusive(members: &str, stat: &str) -> bool {
    members.trim() == std::process::id().to_string() &&
        stat.lines().any(|line| line == "nr_descendants 0")
}

/// Require both process cessation and a disposed scratch directory.
fn idle(runtime: &Runtime) -> Result<()> {
    let members = read_to_string("/sys/fs/cgroup/cgroup.procs")?;
    let events = read_to_string("/sys/fs/cgroup/cgroup.stat")?;
    ensure!(
        exclusive(&members, &events),
        "Unconfirmed container cleanup"
    );
    if runtime.slot.budget.scratch_bytes != 0 {
        ensure!(read_dir(SCRATCH)?.next().is_none(), "Dirty scratch");
    }
    Ok(())
}

/// Compare exact cgroup rate and byte limits using wide integer products.
fn rate_matches(
    cpu: &str,
    memory: &str,
    budget: crate::domain::Budget,
) -> Result<bool> {
    let (quota, period) =
        cpu.trim().split_once(' ').context("Missing CPU limit")?;
    let period = period.parse::<u64>()?;
    let quota = quota.parse::<u64>()?;
    let bytes = memory.trim().parse::<u64>()?;
    Ok(period != 0 &&
        u128::from(quota) * 1000 ==
            u128::from(period) * u128::from(budget.cpu_millis) &&
        bytes == budget.memory_bytes)
}

/// Check actual kernel ceilings before admission and again before each spawn.
fn check_limits(runtime: &Runtime) -> Result<()> {
    ensure!(
        std::process::id() == 1 && nix::unistd::getuid().as_raw() == 1000,
        "Unexpected container identity"
    );
    let budget = runtime.slot.budget;
    let cpu = read_to_string("/sys/fs/cgroup/cpu.max")?;
    let memory = read_to_string("/sys/fs/cgroup/memory.max")?;
    ensure!(
        rate_matches(&cpu, &memory, budget)?,
        "Resource limit mismatch"
    );
    if budget.scratch_bytes != 0 {
        let fs = statfs(Path::new(SCRATCH))?;
        ensure!(
            fs.filesystem_type() == TMPFS_MAGIC &&
                fs.blocks().checked_mul(u64::try_from(fs.block_size())?) ==
                    Some(budget.scratch_bytes),
            "Scratch mismatch"
        );
    }
    idle(runtime)
}

/// Pin the actual launcher arguments before its opaque payload separator.
/// A placeholder elsewhere in the command does not bind the executable.
fn sealed_command(args: &[String]) -> bool {
    const PREFIX: [&str; 7] = [
        "--layout",
        "/artifacts",
        "--artifact-sha256",
        "@ARTIFACT@",
        "--parent-pid",
        "@PARENT@",
        "--",
    ];
    args.len() <= PREFIX.len() + 32 &&
        args.iter()
            .take(PREFIX.len())
            .map(String::as_str)
            .eq(PREFIX)
}

/// Confine the dynamic loader to the same immutable tree as the binary.
/// Approved application variables remain outside the controller protocol.
fn workspace_environment(runtime: &Runtime) -> bool {
    let Some(root) = runtime.program.parent().and_then(Path::to_str) else {
        return false;
    };
    let triple = if cfg!(target_arch = "aarch64") {
        "aarch64-linux-gnu"
    } else {
        "x86_64-linux-gnu"
    };
    let libraries = format!("{root}/usr/lib/{triple}:{root}/lib/{triple}");
    runtime
        .environment
        .iter()
        .all(|(key, value)| match key.as_str() {
            "LD_LIBRARY_PATH" => value == &libraries,
            "PATH" => value == "/",
            "HOME" | "TMPDIR" => value == "@WORK@",
            "LANG" => value == "C.UTF-8",
            "SOURCE_DATE_EPOCH" => value == "0",
            _ if key.ends_with("_WORKER_ROOTFS") => value == root,
            _ if key.ends_with("_PARENT_PID") => value == "@PARENT@",
            _ if key.ends_with("_WORKSPACE") => value == "@WORK@",
            _ if key.ends_with("_UNTRUSTED_MODE") => value == "1",
            _ => false,
        })
}

/// Derive the executable pin from the operator's immutable runtime class.
/// Only a sealed launch may distinguish a launcher pin from its artifact.
fn expected_program(runtime: &Runtime) -> Result<[u8; 32]> {
    runtime.slot.validate()?;
    ensure!(
        runtime.program.is_absolute() &&
            crate::domain::bounded_runtime(
                runtime.slot.profile,
                runtime.wall_seconds,
                runtime.output_limit
            ),
        "Unsupported runtime"
    );
    let pin = match (runtime.slot.profile, runtime.launcher_sha256) {
        (Profile::Sealed, Some(pin))
            if pin != [0; 32] &&
                sealed_command(&runtime.args) &&
                runtime.environment.is_empty() =>
        {
            pin
        },
        (Profile::Verdict, None)
            if runtime.environment.is_empty() &&
                runtime.args == ["@PARENT@"] =>
        {
            runtime.slot.artifact
        },
        (Profile::Workspace, None)
            if runtime.args.is_empty() && workspace_environment(runtime) =>
        {
            runtime.slot.artifact
        },
        _ => anyhow::bail!("Invalid runtime binding"),
    };
    Ok(pin)
}

/// Hash the held file, which remains open through every child launch.
fn verify_program(binary: &mut File, expected: [u8; 32]) -> Result<()> {
    let mut hash = Sha256::new();
    std::io::copy(binary, &mut hash)?;
    ensure!(
        <[u8; 32]>::from(hash.finalize()) == expected,
        "Artifact mismatch"
    );
    Ok(())
}

/// Reject mutable mounts and verify the runtime before exposing the socket.
fn attest(runtime: &Runtime) -> Result<File> {
    let expected = expected_program(runtime)?;
    check_limits(runtime)?;
    let mut binary = File::open(&runtime.program)?;
    ensure!(
        binary.metadata()?.is_file() &&
            fstatvfs(&binary)?.flags().contains(FsFlags::ST_RDONLY),
        "Worker requires read-only storage"
    );
    verify_program(&mut binary, expected)?;
    Ok(binary)
}

/// Outer errors invalidate the supervisor. An inner error is a failed
/// operation whose worker has nevertheless been reaped and disposed.
async fn execute(
    binary: &File,
    runtime: &Runtime,
    stream: &mut UnixStream,
    input: Vec<u8>,
) -> Result<Result<Vec<u8>>> {
    check_limits(runtime)?;
    let workspace = prepare_workspace(runtime, Path::new(SCRATCH))?;
    let cwd = workspace
        .as_ref()
        .map_or(Path::new("/"), tempfile::TempDir::path);
    let child = spawn(binary, runtime, cwd)?;
    let result = supervise(child, runtime, stream, input).await?;
    dispose(workspace)?;
    idle(runtime)?;
    Ok(result)
}

/// Allocate one fresh directory only after the cgroup and mount checks.
fn prepare_workspace(
    runtime: &Runtime,
    base: &Path,
) -> Result<Option<tempfile::TempDir>> {
    if runtime.slot.budget.scratch_bytes == 0 {
        return Ok(None);
    }
    Ok(Some(
        tempfile::Builder::new().prefix("run-").tempdir_in(base)?,
    ))
}

/// Propagate deletion errors so the slot cannot advertise a clean exit.
fn dispose(workspace: Option<tempfile::TempDir>) -> Result<()> {
    if let Some(directory) = workspace {
        directory.close()?;
    }
    Ok(())
}

/// Expand only operator-controlled placeholders into a clean process image.
fn spawn(
    binary: &File,
    runtime: &Runtime,
    cwd: &Path,
) -> Result<tokio::process::Child> {
    let mut artifact = String::with_capacity(64);
    for byte in runtime.slot.artifact {
        use std::fmt::Write as _;
        write!(&mut artifact, "{byte:02x}")?;
    }
    let expand = |s: &String| {
        s.replace("@PARENT@", &std::process::id().to_string())
            .replace("@ARTIFACT@", &artifact)
            .replace("@WORK@", cwd.to_string_lossy().as_ref())
    };
    let child = Command::new(format!("/proc/self/fd/{}", binary.as_raw_fd()))
        .env_clear()
        .envs(
            runtime
                .environment
                .iter()
                .map(|(key, value)| (key, expand(value))),
        )
        .args(runtime.args.iter().map(expand))
        .current_dir(cwd)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;
    Ok(child)
}

/// Pump pipes concurrently. The extra byte detects excess output even when
/// the child blocks trying to write a second frame.
async fn exchange(
    child: &mut tokio::process::Child,
    input: &[u8],
    output_limit: usize,
) -> Result<Vec<u8>> {
    let mut stdin = child.stdin.take().context("No input")?;
    let stdout = child.stdout.take().context("No output")?;
    let mut output = Vec::new();
    let write = async {
        stdin.write_all(input).await?;
        drop(stdin);
        Ok::<_, anyhow::Error>(())
    };
    let mut reader = stdout.take(u64::try_from(output_limit)? + 1);
    let read = async {
        reader.read_to_end(&mut output).await?;
        ensure!(output.len() <= output_limit, "Oversized output");
        Ok::<_, anyhow::Error>(())
    };
    tokio::try_join!(write, read)?;
    let status = child.wait().await?;
    ensure!(status.success(), "Worker rejected {status}");
    Ok(output)
}

/// Retain process ownership through timeout, cancellation and I/O failure.
async fn supervise(
    mut child: tokio::process::Child,
    runtime: &Runtime,
    stream: &mut UnixStream,
    input: Vec<u8>,
) -> Result<Result<Vec<u8>>> {
    let result = tokio::select! {
        biased;
        _=stream.read_u8()=>Err(anyhow::anyhow!("Cancelled")),
        _=tokio::time::sleep(Duration::from_secs(runtime.wall_seconds))=>Err(anyhow::anyhow!("Deadline")),
        result=exchange(&mut child,&input,runtime.output_limit)=>result,
    };
    if child.try_wait()?.is_none() {
        child.start_kill()?;
    }
    child.wait().await?;
    Ok(result)
}

/// Decode and verify the complete bounded request before untrusted work.
async fn read_dispatch(
    stream: &mut UnixStream,
    runtime: &Runtime,
) -> Result<(Dispatch, Option<Vec<u8>>)> {
    let command: Dispatch =
        serde_json::from_slice(&receive(stream, 4096).await?)?;
    ensure!(command.slot == runtime.slot, "Slot mismatch");
    let input = if let Some(expected) = command.input {
        let frame = receive(stream, MAX_RPC).await?;
        ensure!(
            galadril_execution_protocol::digest(&frame) == expected,
            "Dispatch input changed"
        );
        Some(frame)
    } else {
        None
    };
    Ok((command, input))
}

/// Return no output on failure. A separate challenge carries exit evidence.
async fn reply(
    stream: &mut UnixStream,
    result: Result<Vec<u8>>,
) -> Result<()> {
    stream.write_u8(u8::from(result.is_ok())).await?;
    if let Ok(bytes) = result {
        send(stream, &bytes).await?;
    }
    Ok(())
}

/// A malformed request must not claim a child or trigger a cleanup refund.
async fn authenticate(
    stream: &mut UnixStream,
    runtime: &Runtime,
) -> Result<(Dispatch, Option<Vec<u8>>)> {
    ensure!(
        stream.peer_cred()?.uid() == 10001,
        "Wrong controller identity"
    );
    let request =
        timeout(Duration::from_secs(3), read_dispatch(stream, runtime))
            .await??;
    idle(runtime)?;
    Ok(request)
}

/// A fence can only follow the prior reaped child in this serial accept loop.
async fn confirm(stream: &mut UnixStream, id: uuid::Uuid) -> Result<()> {
    let evidence = Termination {
        id,
        reaped: true,
        empty: true,
        disposed: true,
    };
    send(stream, &serde_json::to_vec(&evidence)?).await
}

/// Process a single authenticated connection in the serial accept loop.
async fn serve_one(
    binary: &File,
    runtime: &Runtime,
    mut stream: UnixStream,
    busy: &mut bool,
) -> Result<()> {
    let (command, input) = authenticate(&mut stream, runtime).await?;
    if let Some(input) = input {
        *busy = true;
        let result = execute(binary, runtime, &mut stream, input).await?;
        *busy = false;
        timeout(Duration::from_secs(3), reply(&mut stream, result)).await??;
    } else {
        ensure!(!*busy, "Unconfirmed exit");
        confirm(&mut stream, command.operation).await?;
    }
    Ok(())
}

/// Remove only stale socket nodes. Never replace unexpected storage.
fn bind_socket(socket: &Path) -> Result<UnixListener> {
    use std::os::unix::fs::FileTypeExt;
    match socket.symlink_metadata() {
        Ok(info) if info.file_type().is_socket() => {
            std::fs::remove_file(socket)?
        },
        Ok(_) => anyhow::bail!("Unexpected socket node"),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {},
        Err(error) => return Err(error.into()),
    }
    let listener = UnixListener::bind(socket)?;
    std::fs::set_permissions(socket, Permissions::from_mode(0o660))?;
    Ok(listener)
}

/// Keep the process fail-closed after any uncertain child or cleanup error.
pub(crate) async fn serve() -> Result<()> {
    let runtime: Runtime = read(Path::new("/etc/execution/runtime.json"))?;
    let binary = attest(&runtime)?;
    let listener = bind_socket(Path::new(SOCKET))?;
    accept(&listener, &binary, &runtime).await
}

/// Any loss of child ownership ends the supervisor and its PID namespace.
async fn accept(
    listener: &UnixListener,
    binary: &File,
    runtime: &Runtime,
) -> Result<()> {
    let mut busy = false;
    loop {
        let (stream, _) = listener.accept().await?;
        if serve_one(binary, runtime, stream, &mut busy).await.is_err() {
            ensure!(!busy, "Unable to confirm cleanup");
            idle(runtime)?;
        }
    }
}

#[cfg(test)]
mod tests;
