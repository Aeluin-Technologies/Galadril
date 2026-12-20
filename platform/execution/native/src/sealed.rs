//! A verified, sealed executable, one PID and only protocol pipes.
use std::convert::Infallible;
use std::ffi::{CStr, CString};
use std::fs::{File, metadata};
use std::io::Write;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::fs::FileTypeExt;
use std::path::Path;

use anyhow::{Result, ensure};
use nix::fcntl::{AtFlags, FcntlArg, OFlag, SealFlag, fcntl, open};
use nix::sys::memfd::{MFdFlags, memfd_create};
use nix::sys::stat::Mode;
use nix::unistd::{Pid, dup2_stderr, execveat};
use serde_json::{Value, json};

use crate::kernel::{Limits, guard_parent, install};

const SYSCALLS: &[&str] = &[
    "brk",
    "clock_gettime",
    "close",
    "exit",
    "exit_group",
    "fstat",
    "futex",
    "getpid",
    "getrandom",
    "gettid",
    "madvise",
    "mmap",
    "mprotect",
    "mremap",
    "munmap",
    "ppoll",
    "rseq",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "sched_getaffinity",
    "set_robust_list",
    "set_tid_address",
    "sigaltstack",
    "uname",
];

fn argument(index: u8, value: u64) -> Value {
    json!({"index": index, "type": "qword", "op": "eq", "val": value})
}

fn syscall(name: &str, args: &[Value]) -> Value {
    json!({"syscall": name, "args": args})
}

fn seccomp_policy(fd: RawFd) -> Result<Value> {
    let arch = std::env::consts::ARCH;
    let mut filter: Vec<Value> = SYSCALLS
        .iter()
        .map(|name| json!({"syscall": name}))
        .collect();
    if arch == "x86_64" {
        filter.extend(
            ["arch_prctl", "poll"]
                .iter()
                .map(|name| json!({"syscall": name})),
        );
    }
    filter.push(syscall(
        "execveat",
        &[
            argument(0, u64::try_from(fd)?),
            argument(4, u64::try_from(AtFlags::AT_EMPTY_PATH.bits())?),
        ],
    ));
    // Only stdin reads and protocol stdout writes can reach the supervisor.
    for name in ["read", "readv"] {
        filter.push(syscall(name, &[argument(0, 0)]));
    }
    for name in ["write", "writev"] {
        filter.push(syscall(name, &[argument(0, 1)]));
    }
    // A read-only process limit query and standard FD availability checks.
    filter.push(syscall("prlimit64", &[argument(0, 0), argument(2, 0)]));
    filter.push(syscall(
        "fcntl",
        &[argument(1, u64::try_from(nix::libc::F_GETFD)?)],
    ));

    Ok(json!({
        "sealed": {
            "mismatch_action": {"errno": nix::libc::EPERM},
            "match_action": "allow",
            "filter": filter,
        }
    }))
}

/// Verify an immutable OCI manifest and replace the supervised process.
///
/// # Errors
/// Invalid parent, artifact, pipes or kernel restrictions prevent execution.
pub fn launch(
    layout: &Path,
    digest: &str,
    parent: i32,
    args: &[CString],
) -> Result<Infallible> {
    guard_parent(Pid::from_raw(parent))?;
    let bytes = crate::artifact::verified_executable(layout, digest)?;
    for stream in 0..=1 {
        ensure!(
            metadata(format!("/proc/self/fd/{stream}"))?
                .file_type()
                .is_fifo(),
            "Isolated plugin requires standard pipes"
        );
    }
    dup2_stderr(open(
        "/dev/null",
        OFlag::O_WRONLY | OFlag::O_CLOEXEC,
        Mode::empty(),
    )?)?;
    let mut executable = File::from(memfd_create(
        c"galadril-plugin",
        MFdFlags::MFD_CLOEXEC | MFdFlags::MFD_ALLOW_SEALING,
    )?);
    executable.write_all(&bytes)?;
    fcntl(
        &executable,
        FcntlArg::F_ADD_SEALS(
            SealFlag::F_SEAL_WRITE |
                SealFlag::F_SEAL_GROW |
                SealFlag::F_SEAL_SHRINK |
                SealFlag::F_SEAL_SEAL,
        ),
    )?;

    ensure!(executable.as_raw_fd() > 2, "Invalid executable descriptor");

    // Landlock denies path execution. The only anonymous executable is
    // sealed and its descriptor closes on the successful execveat.
    let fd = executable.as_raw_fd();
    install(
        &seccomp_policy(fd)?,
        "sealed",
        Limits {
            memory: 512 * 1024 * 1024,
            cpu: (30, 35),
            descriptors: 64,
            file: 0,
        },
        Some(fd),
        None,
    )?;
    let env: &[&CStr] = &[];
    Ok(execveat(
        &executable,
        c"",
        args,
        env,
        AtFlags::AT_EMPTY_PATH,
    )?)
}
