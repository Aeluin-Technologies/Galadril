//! A verified, sealed executable, one PID and only protocol pipes.
use std::convert::Infallible;
use std::ffi::{CStr, CString};
use std::fs::File;
use std::io::Write;
use std::os::fd::{AsRawFd, RawFd};
use std::path::Path;

use anyhow::{Result, ensure};
use nix::fcntl::{AtFlags, FcntlArg, SealFlag, fcntl};
use nix::sys::memfd::{MFdFlags, memfd_create};
use nix::unistd::{Pid, execveat};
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
    "mremap",
    "munmap",
    "ppoll",
    "rseq",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "set_robust_list",
    "set_tid_address",
    "sigaltstack",
    "uname",
];

/// Compare the complete argument word, including its high bits.
fn argument(index: u8, value: u64) -> Value {
    json!({"index": index, "type": "qword", "op": "eq", "val": value})
}

/// Bind a call to the conjunction of all requested restrictions.
fn syscall(name: &str, args: &[Value]) -> Value {
    json!({"syscall": name, "args": args})
}

/// Grant one sealed descriptor the launch permission.
fn seccomp_policy(fd: RawFd) -> Result<Value> {
    ensure!(fd > 2, "Invalid executable descriptor");
    let arch = std::env::consts::ARCH;
    let mut filter: Vec<Value> = SYSCALLS
        .iter()
        .map(|name| json!({"syscall": name}))
        .collect();
    crate::workspace::memory_rules(&mut filter);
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

/// Keep the file private and require kernel-enforced seals before execution.
fn seal(bytes: &[u8]) -> Result<File> {
    let mut executable = File::from(memfd_create(
        c"galadril-plugin",
        MFdFlags::MFD_CLOEXEC | MFdFlags::MFD_ALLOW_SEALING,
    )?);
    executable.write_all(bytes)?;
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

    Ok(executable)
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
    let executable = seal(&bytes)?;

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

#[cfg(test)]
mod tests {
    use anyhow::Context;
    use serde_json::Value;

    use super::{AsRawFd, Result, Write, seal, seccomp_policy};

    /// A successful verification cannot be followed by writes or truncation.
    #[test]
    fn sealed_bytes_are_immutable_and_bound_to_one_descriptor() -> Result<()> {
        let mut file = seal(b"opaque fixture")?;
        assert!(file.write_all(b"changed").is_err());
        assert!(file.set_len(0).is_err());
        let fd = file.as_raw_fd();
        for bad in [-1, 0, 1, 2] {
            assert!(seccomp_policy(bad).is_err());
        }
        let policy = seccomp_policy(fd)?;
        let program = crate::kernel::compile(&policy, "sealed")?;
        assert!(!program.is_empty());
        let rules = policy
            .pointer("/sealed/filter")
            .and_then(Value::as_array)
            .context("missing filter")?;
        let mut launch = rules
            .iter()
            .filter(|v| v.get("syscall") == Some(&Value::from("execveat")));
        let rule = launch.next().context("missing launch")?;
        assert_eq!(rule.pointer("/args/0/val"), Some(&Value::from(fd)));
        assert_eq!(
            rule.pointer("/args/1/val"),
            Some(&Value::from(nix::libc::AT_EMPTY_PATH))
        );
        assert!(launch.next().is_none());
        Ok(())
    }
}
