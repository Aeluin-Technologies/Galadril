//! Process setup must complete on the sole thread before receiving input.
use std::fs::read_dir;
use std::os::fd::RawFd;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::Path;

use anyhow::{Context, Result, ensure};
use landlock::{
    ABI, Access, AccessFs, CompatLevel, Compatible, PathBeneath, PathFd,
    Ruleset, RulesetAttr, RulesetCreatedAttr, RulesetStatus,
};
use nix::errno::Errno;
use nix::fcntl::{OFlag, open};
use nix::sys::prctl;
use nix::sys::resource::{Resource, setrlimit};
use nix::sys::signal::{SigSet, Signal};
use nix::sys::stat::{Mode, umask};
use nix::unistd::{Pid, close, dup2_stderr, geteuid, getppid, getuid};
use serde_json::Value;

use crate::workspace;

#[derive(Clone, Copy)]
pub(crate) struct Limits {
    pub(crate) memory: u64,
    pub(crate) cpu: (u64, u64),
    pub(crate) descriptors: u64,
    pub(crate) file: u64,
}

/// Verify authority and signal state after installing parent protection.
fn check_attributes() -> Result<()> {
    let status = std::fs::read_to_string("/proc/self/status")?;
    let field = |key: &str| -> Result<u64> {
        let value = status
            .lines()
            .find_map(|line| line.strip_prefix(key))
            .context("Missing process attribute")?;
        Ok(u64::from_str_radix(value.trim(), 16)?)
    };
    for key in ["CapInh:", "CapPrm:", "CapEff:", "CapAmb:", "TracerPid:"] {
        ensure!(field(key)? == 0, "Privileged worker or debugger");
    }
    let ignored = field("SigIgn:")?;
    for signal in [Signal::SIGXCPU, Signal::SIGXFSZ, Signal::SIGTERM] {
        let bit = u32::try_from(signal as i32 - 1)?;
        ensure!(ignored & (1_u64 << bit) == 0, "Ignored supervision signal");
    }
    SigSet::empty().thread_set_mask()?;
    umask(Mode::from_bits_truncate(0o077));
    ensure!(
        !prctl::get_dumpable()? &&
            prctl::get_no_new_privs()? &&
            prctl::get_pdeathsig()? == Some(Signal::SIGKILL),
        "Process protection unavailable"
    );
    Ok(())
}

/// Reject inherited regular files and keep diagnostics out of worker I/O.
fn standard_streams(verdict: bool) -> Result<()> {
    ensure!(
        std::fs::metadata("/proc/self/fd/0")?.file_type().is_fifo(),
        "Expected stdin pipe"
    );
    let out = std::fs::metadata("/proc/self/fd/1")?;
    ensure!(
        out.file_type().is_fifo() ||
            (verdict &&
                out.file_type().is_char_device() &&
                out.rdev() == std::fs::metadata("/dev/null")?.rdev()),
        "Expected stdout pipe"
    );
    dup2_stderr(open(
        "/dev/null",
        OFlag::O_WRONLY | OFlag::O_CLOEXEC,
        Mode::empty(),
    )?)?;
    Ok(())
}

/// Pin the expected parent on both sides of the death-signal installation.
pub(crate) fn guard_parent(parent: Pid) -> Result<()> {
    ensure!(
        !getuid().is_root() && getuid() == geteuid() && parent.as_raw() > 0,
        "Unprivileged supervision required"
    );
    let mut tasks = read_dir("/proc/self/task")?;
    ensure!(
        tasks.next().transpose()?.is_some() &&
            tasks.next().transpose()?.is_none(),
        "Isolation requires a single thread"
    );
    ensure!(getppid() == parent, "Missing supervisor");
    prctl::set_pdeathsig(Signal::SIGKILL)?;
    ensure!(getppid() == parent, "Supervisor exited during setup");
    prctl::set_dumpable(false)?;
    prctl::set_no_new_privs()?;
    setrlimit(Resource::RLIMIT_CORE, 0, 0)?;
    check_attributes()
}

/// Close all non-protocol descriptors except the held executable.
fn close_inherited(keep: Option<RawFd>) -> Result<()> {
    // Drop the iterator before closing any FDs. Its own entry may have
    // disappeared by the time the list is traversed.
    let descriptors = read_dir("/proc/self/fd")?
        .map(|entry| -> Result<RawFd> {
            Ok(entry?
                .file_name()
                .to_str()
                .context("Invalid descriptor")?
                .parse()?)
        })
        .collect::<Result<Vec<_>>>()?;
    for fd in descriptors
        .into_iter()
        .filter(|fd| *fd > 2 && Some(*fd) != keep)
    {
        match close(fd) {
            Ok(()) | Err(Errno::EBADF) => {},
            Err(error) => return Err(error.into()),
        }
    }
    Ok(())
}

/// Grant separate read and scratch rights before making the rules permanent.
fn restrict_filesystem(directories: Option<(&Path, &Path)>) -> Result<()> {
    let all = AccessFs::from_all(ABI::V3);
    let mut rules = Ruleset::default()
        .set_compatibility(CompatLevel::HardRequirement)
        .handle_access(all)?
        .create()?;
    if let Some((public, scratch)) = directories {
        ensure!(
            public.parent().is_some() &&
                scratch.parent().is_some() &&
                !public.starts_with(scratch) &&
                !scratch.starts_with(public),
            "Overlapping worker resources"
        );
        std::env::set_current_dir(scratch)?;
        rules = rules
            .add_rule(PathBeneath::new(
                PathFd::new(public)?,
                AccessFs::ReadFile | AccessFs::ReadDir,
            ))?
            .add_rule(PathBeneath::new(
                PathFd::new(scratch)?,
                all & !AccessFs::Execute,
            ))?;
    } else {
        std::env::set_current_dir("/")?;
    }
    let status = rules.restrict_self()?;
    ensure!(
        status.ruleset == RulesetStatus::FullyEnforced && status.no_new_privs,
        "Mandatory filesystem policy unavailable"
    );
    Ok(())
}

/// Compile the named filter before irreversibly changing process state.
pub(super) fn compile(
    policy: &Value,
    name: &str,
) -> Result<seccompiler::BpfProgram> {
    let encoded = serde_json::to_vec(policy)?;
    let mut filters = seccompiler::compile_from_json(
        encoded.as_slice(),
        std::env::consts::ARCH.try_into()?,
    )?;
    filters.remove(name).context("Missing syscall filter")
}

/// Set both soft and hard limits. Any partial application is fatal.
fn restrict_resources(limits: Limits) -> Result<()> {
    for (resource, bound) in [
        (Resource::RLIMIT_NPROC, 0),
        (Resource::RLIMIT_AS, limits.memory),
        (Resource::RLIMIT_FSIZE, limits.file),
        (Resource::RLIMIT_NOFILE, limits.descriptors),
    ] {
        setrlimit(resource, bound, bound)?;
    }
    setrlimit(Resource::RLIMIT_CPU, limits.cpu.0, limits.cpu.1)?;
    Ok(())
}

/// Complete every guard before the first byte of untrusted data is decoded.
pub(crate) fn install(
    policy: &Value,
    name: &str,
    limits: Limits,
    executable: Option<RawFd>,
    directories: Option<(&Path, &Path)>,
) -> Result<()> {
    let filter = compile(policy, name)?;
    standard_streams(name == "inspect")?;
    close_inherited(executable)?;
    // Landlock needs a ruleset descriptor even for the three-FD profile.
    restrict_filesystem(directories)?;
    restrict_resources(limits)?;
    seccompiler::apply_filter(&filter)?;
    Ok(())
}

/// Restrict a UID 1000 worker to public inputs and disjoint private scratch.
///
/// # Errors
/// Invalid identities, paths or unavailable kernel controls reject startup.
pub fn restrict_workspace(
    parent: i32,
    public: &Path,
    scratch: &Path,
) -> Result<()> {
    ensure!(getuid().as_raw() == 1000, "Dedicated worker UID required");
    guard_parent(Pid::from_raw(parent))?;
    let public = public.canonicalize()?;
    let scratch = scratch.canonicalize()?;
    install(
        &workspace::seccomp_policy(std::env::consts::ARCH)?,
        "engine",
        Limits {
            memory: workspace::MEMORY_BYTES,
            cpu: (workspace::CPU_SOFT_SECONDS, workspace::CPU_HARD_SECONDS),
            file: workspace::FILE_BYTES,
            descriptors: workspace::FILE_DESCRIPTORS,
        },
        None,
        Some((&public, &scratch)),
    )
}
