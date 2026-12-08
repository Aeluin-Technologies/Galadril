//! Integrity and kernel isolation before replacing the supervised PID.

use std::convert::Infallible;
use std::ffi::{CStr, CString};
use std::fs::{File, metadata, read_dir};
use std::io::Write;
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::fs::FileTypeExt;

use anyhow::{Context, Result, ensure};
use landlock::{
    ABI, Access, AccessFs, CompatLevel, Compatible, Ruleset, RulesetAttr,
    RulesetStatus,
};
use nix::errno::Errno;
use nix::fcntl::{AtFlags, FcntlArg, OFlag, SealFlag, fcntl, open};
use nix::sys::memfd::{MFdFlags, memfd_create};
use nix::sys::prctl::{set_dumpable, set_pdeathsig};
use nix::sys::resource::{Resource, setrlimit};
use nix::sys::signal::Signal;
use nix::sys::stat::Mode;
use nix::unistd::{
    Pid, close, dup2_stderr, execveat, geteuid, getppid, getuid,
};
use serde_json::{Value, json};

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

fn syscall(name: &str, args: Vec<Value>) -> Value {
    json!({"syscall": name, "args": args})
}

fn apply_seccomp(fd: RawFd) -> Result<()> {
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
        vec![
            argument(0, u64::try_from(fd)?),
            argument(4, u64::try_from(AtFlags::AT_EMPTY_PATH.bits())?),
        ],
    ));
    // Only stdin reads and protocol stdout writes can reach the supervisor.
    for name in ["read", "readv"] {
        filter.push(syscall(name, vec![argument(0, 0)]));
    }
    for name in ["write", "writev"] {
        filter.push(syscall(name, vec![argument(0, 1)]));
    }
    // A read-only process limit query and standard FD availability checks.
    filter.push(syscall("prlimit64", vec![argument(0, 0), argument(2, 0)]));
    filter.push(syscall(
        "fcntl",
        vec![argument(1, u64::try_from(nix::libc::F_GETFD)?)],
    ));

    let policy = serde_json::to_vec(&json!({
        "plugin": {
            "mismatch_action": {"errno": nix::libc::EPERM},
            "match_action": "allow",
            "filter": filter,
        }
    }))?;
    let compiled =
        seccompiler::compile_from_json(policy.as_slice(), arch.try_into()?)?;
    seccompiler::apply_filter(
        compiled.get("plugin").context("Missing plugin filter")?,
    )?;
    Ok(())
}

fn close_inherited_descriptors(executable: RawFd) -> Result<()> {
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
    let descriptors = read_dir("/proc/self/fd")?
        .map(|entry| -> Result<RawFd> {
            Ok(entry?
                .file_name()
                .to_str()
                .context("Invalid descriptor")?
                .parse()?)
        })
        .collect::<Result<Vec<_>>>()?;
    for descriptor in descriptors
        .into_iter()
        .filter(|fd| *fd > 2 && *fd != executable)
    {
        match close(descriptor) {
            Ok(()) | Err(Errno::EBADF) => {},
            Err(error) => return Err(error.into()),
        }
    }
    Ok(())
}

pub(super) fn verify_parent(parent: Pid) -> Result<()> {
    ensure!(
        !getuid().is_root() && !geteuid().is_root() && parent.as_raw() > 0,
        "Unprivileged supervision required"
    );
    ensure!(getppid() == parent, "Unexpected plugin supervisor");
    set_pdeathsig(Signal::SIGKILL)?;
    ensure!(getppid() == parent, "Plugin supervisor exited during setup");
    set_dumpable(false)?;
    Ok(())
}

pub(super) fn replace_child(
    bytes: &[u8],
    args: &[CString],
) -> Result<Infallible> {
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

    let mut threads = read_dir("/proc/self/task")?;
    ensure!(
        threads.next().transpose()?.is_some() &&
            threads.next().transpose()?.is_none(),
        "Plugin launcher must be single-threaded"
    );
    drop(threads);
    for (resource, soft, hard) in [
        (Resource::RLIMIT_AS, 512 * 1024 * 1024, 512 * 1024 * 1024),
        (Resource::RLIMIT_CPU, 30, 35),
        (Resource::RLIMIT_NOFILE, 64, 64),
        (Resource::RLIMIT_CORE, 0, 0),
    ] {
        setrlimit(resource, soft, hard)?;
    }
    close_inherited_descriptors(executable.as_raw_fd())?;

    // Deny path execution too: seccomp cannot distinguish empty and
    // absolute path strings in execveat. Landlock leaves the anonymous
    // sealed file usable, and there is no other anonymous executable FD.
    let status = Ruleset::default()
        .set_compatibility(CompatLevel::HardRequirement)
        .handle_access(AccessFs::from_all(ABI::V3))?
        .create()?
        .restrict_self()?;
    ensure!(
        status.ruleset == RulesetStatus::FullyEnforced && status.no_new_privs,
        "Landlock unavailable"
    );
    apply_seccomp(executable.as_raw_fd())?;

    let env: &[&CStr] = &[];
    Ok(execveat(
        &executable,
        c"",
        args,
        env,
        AtFlags::AT_EMPTY_PATH,
    )?)
}
