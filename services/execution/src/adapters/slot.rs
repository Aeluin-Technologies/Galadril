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

fn idle(runtime: &Runtime) -> Result<(bool, bool)> {
    let members = read_to_string("/sys/fs/cgroup/cgroup.procs")?;
    let events = read_to_string("/sys/fs/cgroup/cgroup.stat")?;
    let empty = members.trim() == std::process::id().to_string() &&
        events.lines().any(|line| line == "nr_descendants 0");
    let disposed = runtime.slot.budget.scratch_bytes == 0 ||
        read_dir(SCRATCH)?.next().is_none();
    ensure!(empty && disposed, "Unconfirmed container cleanup");
    Ok((empty, disposed))
}

fn check_limits(runtime: &Runtime) -> Result<()> {
    runtime.slot.validate()?;
    ensure!(
        std::process::id() == 1 &&
            nix::unistd::getuid().as_raw() == 1000 &&
            runtime.program.is_absolute() &&
            (1..=120).contains(&runtime.wall_seconds) &&
            runtime.output_limit <= MAX_RPC,
        "Unsupported runtime"
    );
    let budget = runtime.slot.budget;
    let cpu = read_to_string("/sys/fs/cgroup/cpu.max")?;
    let (quota, period) =
        cpu.trim().split_once(' ').context("Missing CPU limit")?;
    ensure!(
        quota.parse::<u128>()? * 1000 ==
            period.parse::<u128>()? * u128::from(budget.cpu_millis) &&
            read_to_string("/sys/fs/cgroup/memory.max")?
                .trim()
                .parse::<u64>()? ==
                budget.memory_bytes,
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
    idle(runtime)?;
    Ok(())
}

fn attest(runtime: &Runtime) -> Result<File> {
    check_limits(runtime)?;
    let mut binary = File::open(&runtime.program)?;
    ensure!(
        binary.metadata()?.is_file() &&
            fstatvfs(&binary)?.flags().contains(FsFlags::ST_RDONLY),
        "Worker requires read-only storage"
    );
    let expected = match (runtime.slot.profile, runtime.launcher_sha256) {
        (Profile::Sealed, Some(pin))
            if runtime.args.iter().any(|arg| arg == "@ARTIFACT@") &&
                runtime.environment.is_empty() =>
        {
            pin
        },
        (Profile::Verdict, None)
            if runtime.output_limit == 0 &&
                runtime.environment.is_empty() &&
                runtime.slot.budget.scratch_bytes == 0 =>
        {
            runtime.slot.artifact
        },
        (Profile::Workspace, None)
            if runtime.slot.budget.scratch_bytes > 0 &&
                runtime.output_limit > 0 =>
        {
            runtime.slot.artifact
        },
        _ => anyhow::bail!("Invalid runtime binding"),
    };
    let mut hash = Sha256::new();
    std::io::copy(&mut binary, &mut hash)?;
    ensure!(
        <[u8; 32]>::from(hash.finalize()) == expected,
        "Artifact mismatch"
    );
    Ok(binary)
}

async fn execute(
    binary: &File,
    runtime: &Runtime,
    stream: &mut UnixStream,
    input: Vec<u8>,
) -> Result<Result<Vec<u8>>> {
    check_limits(runtime)?;
    let workspace = if runtime.slot.budget.scratch_bytes == 0 {
        None
    } else {
        Some(
            tempfile::Builder::new()
                .prefix("run-")
                .tempdir_in(SCRATCH)?,
        )
    };
    let cwd = workspace
        .as_ref()
        .map_or(Path::new("/"), tempfile::TempDir::path);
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
    let mut child =
        Command::new(format!("/proc/self/fd/{}", binary.as_raw_fd()))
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
    let work = async {
        let mut stdin = child.stdin.take().context("No input")?;
        let stdout = child.stdout.take().context("No output")?;
        let mut output = Vec::new();
        let write = async {
            stdin.write_all(&input).await?;
            drop(stdin);
            Ok::<_, std::io::Error>(())
        };
        let mut reader = stdout.take(u64::try_from(runtime.output_limit)? + 1);
        tokio::try_join!(write, reader.read_to_end(&mut output))?;
        ensure!(output.len() <= runtime.output_limit, "Oversized output");
        let status = child.wait().await?;
        ensure!(status.success(), "Worker rejected {status}");
        Ok::<_, anyhow::Error>(output)
    };
    let result = tokio::select! {
        biased;
        _=stream.read_u8()=>Err(anyhow::anyhow!("Cancelled")),
        _=tokio::time::sleep(Duration::from_secs(runtime.wall_seconds))=>Err(anyhow::anyhow!("Deadline")),
        result=work=>result,
    };
    if child.try_wait()?.is_none() {
        child.start_kill()?;
    }
    child.wait().await?;
    if let Some(directory) = workspace {
        directory.close()?;
    }
    idle(runtime)?;
    Ok(result)
}

async fn serve_one(
    binary: &File,
    runtime: &Runtime,
    mut stream: UnixStream,
    busy: &mut bool,
) -> Result<()> {
    ensure!(
        stream.peer_cred()?.uid() == 10001,
        "Wrong controller identity"
    );
    let read_header = async {
        let command: Dispatch =
            serde_json::from_slice(&receive(&mut stream, 4096).await?)?;
        ensure!(command.slot == runtime.slot, "Slot mismatch");
        let input = if let Some(expected) = command.input {
            let frame = receive(&mut stream, MAX_RPC).await?;
            ensure!(
                galadril_execution_protocol::digest(&frame) == expected,
                "Dispatch input changed"
            );
            Some(frame)
        } else {
            None
        };
        Ok::<_, anyhow::Error>((command, input))
    };
    let (command, input) =
        timeout(Duration::from_secs(3), read_header).await??;
    let (empty, disposed) = idle(runtime)?;
    if let Some(input) = input {
        *busy = true;
        let result = execute(binary, runtime, &mut stream, input).await?;
        *busy = false;
        timeout(Duration::from_secs(3), async {
            stream.write_u8(u8::from(result.is_ok())).await?;
            if let Ok(bytes) = result {
                send(&mut stream, &bytes).await?;
            }
            Ok::<_, anyhow::Error>(())
        })
        .await??;
    } else {
        // This serial accept loop only reaches a fence after the preceding
        // worker was joined, or after a fresh PID namespace attested idle.
        let evidence = Termination {
            id: command.operation,
            reaped: !*busy,
            empty,
            disposed,
        };
        send(&mut stream, &serde_json::to_vec(&evidence)?).await?;
    }
    Ok(())
}

pub(crate) async fn serve() -> Result<()> {
    let runtime: Runtime = read(Path::new("/etc/execution/runtime.json"))?;
    let binary = attest(&runtime)?;
    let socket = Path::new(SOCKET);
    if socket.try_exists()? {
        std::fs::remove_file(socket)?;
    }
    let listener = UnixListener::bind(socket)?;
    std::fs::set_permissions(socket, Permissions::from_mode(0o660))?;
    let mut busy = false;
    loop {
        let (stream, _) = listener.accept().await?;
        if serve_one(&binary, &runtime, stream, &mut busy)
            .await
            .is_err()
        {
            ensure!(!busy, "Unable to confirm cleanup");
            idle(&runtime)?;
        }
    }
}
