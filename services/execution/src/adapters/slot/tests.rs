//! Exercise real files, Unix streams, process teardown and exact limit
//! parsing. PID 1 and cgroup attestation are exercised separately in container
//! tests.
use std::fs::File;
use std::io::{Seek, Write};
use std::path::Path;

use anyhow::{Context, Result};
use galadril_execution_protocol::digest;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use uuid::Uuid;

use super::{
    Dispatch, Runtime, exclusive, expected_program, rate_matches,
    read_dispatch, receive, reply, send, spawn, supervise, verify_program,
};
use crate::domain::{Budget, Profile, Slot};

/// Synthetic operator metadata for pure validation and process I/O checks.
fn runtime() -> Runtime {
    Runtime {
        slot: Slot {
            name: "one".into(),
            service: "service".into(),
            profile: Profile::Verdict,
            artifact: [1; 32],
            budget: Budget {
                cpu_millis: 500,
                memory_bytes: 4096,
                scratch_bytes: 0,
            },
        },
        program: "/bin/cat".into(),
        launcher_sha256: None,
        args: Vec::new(),
        environment: std::collections::BTreeMap::new(),
        wall_seconds: 2,
        output_limit: 0,
    }
}

/// Limit parsers may never accept an unbounded controller or a rounded rate.
#[test]
fn kernel_accounting_requires_exact_rates_and_exclusive_membership()
-> Result<()> {
    let budget = runtime().slot.budget;
    assert!(rate_matches("50000 100000\n", "4096\n", budget)?);
    assert!(!rate_matches("50001 100000", "4096", budget)?);
    assert!(!rate_matches("0 0", "4096", budget)?);
    assert!(!rate_matches("50000 100000", "4097", budget)?);
    assert!(rate_matches("max 100000", "4096", budget).is_err());
    assert!(rate_matches("50000 100000", "max", budget).is_err());
    assert!(rate_matches("invalid", "0", budget).is_err());
    let owner = std::process::id().to_string();
    assert!(exclusive(&owner, "nr_descendants 0\n"));
    assert!(!exclusive(&format!("{owner}\n2"), "nr_descendants 0"));
    assert!(!exclusive(&owner, "nr_descendants 1"));
    assert!(!exclusive(&owner, ""));
    Ok(())
}

/// Reject profile substitutions, writable sealed deployments and altered pins.
#[test]
fn operator_cannot_mix_runtime_classes_or_pin_a_different_file() -> Result<()>
{
    let mut binding = runtime();
    binding.args = vec!["@PARENT@".into()];
    assert_eq!(expected_program(&binding)?, [1; 32]);
    binding.output_limit = 1;
    assert!(expected_program(&binding).is_err());
    binding.args.clear();
    binding.slot.profile = Profile::Workspace;
    assert!(expected_program(&binding).is_err());
    binding.slot.budget.scratch_bytes = 4096;
    assert_eq!(expected_program(&binding)?, [1; 32]);
    binding.launcher_sha256 = Some([4; 32]);
    assert!(expected_program(&binding).is_err());
    binding.slot.profile = Profile::Sealed;
    binding.slot.budget.scratch_bytes = 0;
    assert!(expected_program(&binding).is_err());
    binding.args = vec![
        "--layout",
        "/artifacts",
        "--artifact-sha256",
        "@ARTIFACT@",
        "--parent-pid",
        "@PARENT@",
        "--",
        "run",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(expected_program(&binding)?, [4; 32]);
    binding
        .environment
        .insert("INHERITED".into(), "value".into());
    assert!(expected_program(&binding).is_err());
    let mut file = tempfile::tempfile()?;
    file.write_all(b"approved")?;
    file.rewind()?;
    verify_program(&mut file, digest(b"approved"))?;
    file.rewind()?;
    assert!(verify_program(&mut file, digest(b"other")).is_err());
    Ok(())
}

/// A substituted payload or wrong lease binding must never reach spawn.
#[tokio::test]
async fn dispatch_rejects_spliced_truncated_or_oversized_frames() -> Result<()>
{
    let binding = runtime();
    let mut header = Dispatch {
        slot: binding.slot.clone(),
        operation: Uuid::new_v4(),
        input: Some(digest(b"approved")),
    };
    let (mut host, mut slot) = UnixStream::pair()?;
    for (bytes, accepted) in
        [(b"approved".as_slice(), true), (b"other", false)]
    {
        send(&mut host, &serde_json::to_vec(&header)?).await?;
        send(&mut host, bytes).await?;
        assert_eq!(read_dispatch(&mut slot, &binding).await.is_ok(), accepted);
    }
    header.input = None;
    send(&mut host, &serde_json::to_vec(&header)?).await?;
    assert!(read_dispatch(&mut slot, &binding).await?.1.is_none());
    header.slot.name = "other".into();
    send(&mut host, &serde_json::to_vec(&header)?).await?;
    assert!(read_dispatch(&mut slot, &binding).await.is_err());
    host.write_u32(4097).await?;
    assert!(read_dispatch(&mut slot, &binding).await.is_err());
    host.write_u32(8).await?;
    host.shutdown().await?;
    assert!(read_dispatch(&mut slot, &binding).await.is_err());
    Ok(())
}

/// The process pump must join after overflow, EOF, disconnect and deadline.
#[tokio::test]
async fn real_pipes_are_bounded_and_every_child_is_reaped() -> Result<()> {
    for mode in ["success", "overflow", "disconnect", "deadline", "failed"] {
        let mut binding = runtime();
        binding.output_limit = if mode == "overflow" { 32 } else { 262144 };
        if mode == "disconnect" || mode == "deadline" {
            binding.program = "/bin/sleep".into();
            binding.args = vec!["10".into()];
            binding.wall_seconds = 1;
        } else if mode == "failed" {
            binding.program = "/bin/false".into();
        }
        let file = File::open(&binding.program)?;
        let child = spawn(&file, &binding, Path::new("/"))?;
        let pid = child.id().context("missing pid")?;
        let (mut host, mut slot) = UnixStream::pair()?;
        if mode == "disconnect" {
            host.shutdown().await?;
        }
        let input = if mode == "disconnect" || mode == "deadline" {
            Vec::new()
        } else {
            vec![42; 262144]
        };
        let result = supervise(child, &binding, &mut slot, input).await?;
        if mode == "overflow" {
            let error = result.as_ref().err().context("missing overflow")?;
            assert_eq!(error.to_string(), "Oversized output");
        }
        assert!(!Path::new(&format!("/proc/{pid}")).exists());
        assert_eq!(result.is_ok(), mode == "success");
        if let Ok(ref output) = result {
            assert_eq!(output.len(), 262144);
        }
        let report = reply(&mut slot, result);
        let read = async {
            let code = host.read_u8().await?;
            assert_eq!(code, u8::from(mode == "success"));
            if code == 1 {
                assert_eq!(
                    receive(&mut host, 262144).await?,
                    vec![42; 262144]
                );
            }
            Ok::<_, anyhow::Error>(())
        };
        tokio::try_join!(report, read)?;
    }
    Ok(())
}

/// Reject a mismatched seal even when a later argument contains a valid pin.
#[test]
fn the_profile_pins_the_actual_executable_argument_and_parent() {
    let mut binding = runtime();
    binding.slot.profile = Profile::Sealed;
    binding.launcher_sha256 = Some([3; 32]);
    binding.output_limit = 1024;
    for (artifact, parent, path) in [
        ("other", "@PARENT@", "/artifacts"),
        ("@ARTIFACT@", "1", "/artifacts"),
        ("@ARTIFACT@", "@PARENT@", "relative"),
    ] {
        binding.args = vec![
            "--layout",
            path,
            "--artifact-sha256",
            artifact,
            "--parent-pid",
            parent,
            "--",
            "@ARTIFACT@",
        ]
        .into_iter()
        .map(String::from)
        .collect();
        assert!(expected_program(&binding).is_err());
    }
}

/// A runtime binding cannot enable loader injection before worker setup.
#[test]
fn runtime_rejects_loader_overrides_and_oversized_limits() {
    let mut binding = runtime();
    binding.slot.profile = Profile::Workspace;
    binding.slot.budget.scratch_bytes = 4096;
    binding.output_limit = 1;
    for key in [
        "LD_PRELOAD",
        "LD_AUDIT",
        "GLIBC_TUNABLES",
        "GCONV_PATH",
        "LD_LIBRARY_PATH",
    ] {
        binding.environment = std::collections::BTreeMap::from([(
            key.to_owned(),
            "/scratch".to_owned(),
        )]);
        assert!(expected_program(&binding).is_err(), "{key}");
    }
    binding.environment.clear();
    binding.wall_seconds = 61;
    assert!(expected_program(&binding).is_err());
    binding.wall_seconds = 1;
    binding.output_limit = (16 << 20) + 1;
    assert!(expected_program(&binding).is_err());
}

/// A failed preparation must leave the parent empty and preserve unrelated
/// files.
#[tokio::test]
async fn stale_socket_cleanup_and_fresh_workspace_are_independent()
-> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let base = tempfile::tempdir()?;
    let socket = base.path().join("worker.sock");
    std::fs::write(&socket, b"occupied")?;
    assert!(super::bind_socket(&socket).is_err());
    assert_eq!(std::fs::read(&socket)?, b"occupied");
    std::fs::remove_file(&socket)?;
    drop(super::bind_socket(&socket)?);
    let listener = super::bind_socket(&socket)?;
    assert_eq!(socket.metadata()?.permissions().mode() & 0o777, 0o660);
    let (connect, accept) =
        tokio::join!(UnixStream::connect(&socket), listener.accept());
    let mut host = connect?;
    let (mut slot, _) = accept?;
    let id = Uuid::new_v4();
    super::confirm(&mut slot, id).await?;
    let proof: crate::domain::Termination =
        serde_json::from_slice(&receive(&mut host, 512).await?)?;
    assert!(proof.confirm(Uuid::new_v4()).is_err());
    proof.confirm(id)?;
    let mut binding = runtime();
    assert!(super::prepare_workspace(&binding, base.path())?.is_none());
    binding.slot.budget.scratch_bytes = 4096;
    let workspace = super::prepare_workspace(&binding, base.path())?
        .context("missing workspace")?;
    let path = workspace.path().to_path_buf();
    std::fs::write(path.join("job"), b"input")?;
    super::dispose(Some(workspace))?;
    assert!(!path.try_exists()?);
    assert!(socket.try_exists()?);
    Ok(())
}

/// Reject a non-container process before spawning an otherwise valid worker.
#[tokio::test]
async fn ordinary_process_cannot_act_as_a_slot() -> Result<()> {
    let mut binding = runtime();
    binding.args.push("@PARENT@".into());
    let file = File::open(&binding.program)?;
    assert!(super::attest(&binding).is_err());
    let (host, mut slot) = UnixStream::pair()?;
    drop(host);
    assert!(
        super::execute(&file, &binding, &mut slot, vec![42])
            .await
            .is_err()
    );
    let mut busy = false;
    assert!(
        super::serve_one(&file, &binding, slot, &mut busy)
            .await
            .is_err()
    );
    assert!(!busy);
    Ok(())
}

/// Only operator templates defining immutable paths can reach the loader.
#[test]
fn workspace_paths_cannot_cross_the_read_only_tree() {
    let mut binding = runtime();
    binding.slot.profile = Profile::Workspace;
    binding.slot.budget.scratch_bytes = 4096;
    binding.output_limit = 256;
    let triple = if cfg!(target_arch = "aarch64") {
        "aarch64-linux-gnu"
    } else {
        "x86_64-linux-gnu"
    };
    let libraries = format!("/bin/usr/lib/{triple}:/bin/lib/{triple}");
    for (name, value) in [
        ("LD_LIBRARY_PATH", libraries.as_str()),
        ("PATH", "/"),
        ("LANG", "C.UTF-8"),
        ("SOURCE_DATE_EPOCH", "0"),
        ("HOME", "@WORK@"),
        ("TMPDIR", "@WORK@"),
        ("JOB_WORKSPACE", "@WORK@"),
        ("JOB_PARENT_PID", "@PARENT@"),
        ("JOB_WORKER_ROOTFS", "/bin"),
        ("JOB_UNTRUSTED_MODE", "1"),
    ] {
        binding.environment.insert(name.to_owned(), "wrong".into());
        assert!(expected_program(&binding).is_err());
        binding
            .environment
            .insert(name.to_owned(), value.to_owned());
        assert!(expected_program(&binding).is_ok());
    }
}
