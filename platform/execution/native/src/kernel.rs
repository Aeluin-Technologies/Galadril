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

/// Read the exact procfs value. A missing field is never a zero value.
fn field<'a>(status: &'a str, key: &str) -> Result<&'a str> {
    status
        .lines()
        .find_map(|line| line.strip_prefix(key))
        .map(str::trim)
        .context("Missing process attribute")
}

/// Require the real, effective, saved and filesystem IDs to agree.
fn same_identity(value: &str, expected: u32) -> bool {
    expected != 0 &&
        value
            .split_ascii_whitespace()
            .map(|number| number.parse::<u32>().ok())
            .eq([Some(expected); 4])
}

/// Additional groups can carry independent access to host devices or mounts.
fn check_identity(status: &str, uid: u32, gid: u32) -> Result<()> {
    ensure!(
        same_identity(field(status, "Uid:")?, uid) &&
            same_identity(field(status, "Gid:")?, gid) &&
            field(status, "Groups:")?
                .split_ascii_whitespace()
                .all(|value| value.parse::<u32>() == Ok(gid)),
        "Unexpected worker identity"
    );
    Ok(())
}

/// Reject inherited privileges even if the primary UID is unprivileged.
fn check_authority(status: &str) -> Result<()> {
    for key in ["CapInh:", "CapPrm:", "CapEff:", "CapAmb:", "TracerPid:"] {
        ensure!(
            u64::from_str_radix(field(status, key)?, 16)? == 0,
            "Privileged worker or debugger"
        );
    }
    let ignored = u64::from_str_radix(field(status, "SigIgn:")?, 16)?;
    for signal in [Signal::SIGXCPU, Signal::SIGXFSZ, Signal::SIGTERM] {
        let bit = u32::try_from(signal as i32 - 1)?;
        ensure!(ignored & (1_u64 << bit) == 0, "Ignored supervision signal");
    }
    Ok(())
}

/// Verify authority and signal state after installing parent protection.
fn check_attributes() -> Result<()> {
    let status = std::fs::read_to_string("/proc/self/status")?;
    check_identity(
        &status,
        getuid().as_raw(),
        nix::unistd::getgid().as_raw(),
    )?;
    check_authority(&status)?;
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

/// Snapshot the descriptor table on the only thread before closing files.
/// The enumeration descriptor will disappear when the iterator is dropped.
fn inherited() -> Result<Vec<RawFd>> {
    read_dir("/proc/self/fd")?
        .map(|entry| -> Result<RawFd> {
            Ok(entry?
                .file_name()
                .to_str()
                .context("Invalid descriptor")?
                .parse()?)
        })
        .collect()
}

/// Close all non-protocol descriptors except the held executable.
fn close_inherited(keep: Option<RawFd>) -> Result<()> {
    discard(inherited()?, keep)
}

/// Consume a complete snapshot while tolerating the enumeration FD's closure.
fn discard(descriptors: Vec<RawFd>, keep: Option<RawFd>) -> Result<()> {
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

/// Never grant workspace access to an ancestor or the public runtime.
fn separated(public: &Path, scratch: &Path) -> bool {
    public.parent().is_some() &&
        scratch.parent().is_some() &&
        !public.starts_with(scratch) &&
        !scratch.starts_with(public)
}

/// Build both rules before entering the private directory or restricting it.
fn filesystem_rules(
    directories: Option<(&Path, &Path)>,
) -> Result<landlock::RulesetCreated> {
    let all = AccessFs::from_all(ABI::V3);
    let mut rules = Ruleset::default()
        .set_compatibility(CompatLevel::HardRequirement)
        .handle_access(all)?
        .create()?;
    if let Some((public, scratch)) = directories {
        ensure!(separated(public, scratch), "Overlapping worker resources");
        rules = rules
            .add_rule(PathBeneath::new(
                PathFd::new(public)?,
                AccessFs::ReadFile | AccessFs::ReadDir,
            ))?
            .add_rule(PathBeneath::new(
                PathFd::new(scratch)?,
                all & !AccessFs::Execute,
            ))?;
    }
    Ok(rules)
}

/// Grant separate read and scratch rights before making the rules permanent.
fn restrict_filesystem(directories: Option<(&Path, &Path)>) -> Result<()> {
    let rules = filesystem_rules(directories)?;
    std::env::set_current_dir(
        directories.map_or(Path::new("/"), |(_, scratch)| scratch),
    )?;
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

#[cfg(test)]
mod tests {
    use std::os::fd::AsRawFd;

    use super::{
        Path, Result, check_authority, check_identity, filesystem_rules,
        inherited, same_identity, separated,
    };

    /// Closing a leaked writer delivers EOF while preserving the held FD.
    #[test]
    fn discarded_writer_observes_eof_without_closing_the_held_file()
    -> Result<()> {
        use std::io::Read;
        use std::os::fd::IntoRawFd;
        let (reader, writer) =
            nix::unistd::pipe2(nix::fcntl::OFlag::O_NONBLOCK)?;
        let mut reader = std::fs::File::from(reader);
        let held = reader.as_raw_fd();
        super::discard(vec![0, 1, 2, held, writer.into_raw_fd()], Some(held))?;
        assert_eq!(reader.read(&mut [0])?, 0);
        Ok(())
    }

    /// Missing filters must fail before changing the test process or any
    /// standard stream. The container tests cover the irreversible phase.
    #[test]
    fn missing_policy_never_changes_process_state() {
        let limits = super::Limits {
            memory: 4096,
            cpu: (1, 1),
            file: 0,
            descriptors: 3,
        };
        let rejected = super::install(
            &serde_json::json!({}),
            "absent",
            limits,
            None,
            None,
        );
        assert!(rejected.is_err());
    }

    /// Parse all four identities and allow only the same primary group.
    #[test]
    fn unrelated_groups_and_changed_ids_are_rejected() -> Result<()> {
        let identity =
            "Uid:\t1000 1000 1000 1000\nGid:\t1001 1001 1001 1001\nGroups:\t";
        for groups in ["", "1001", "1001 1001"] {
            check_identity(&format!("{identity}{groups}"), 1000, 1001)?;
        }
        for groups in ["0", "1001 9", "1001 x"] {
            assert!(
                check_identity(&format!("{identity}{groups}"), 1000, 1001)
                    .is_err()
            );
        }
        for ids in [
            "1 1 1 2",
            "1 1 2 1",
            "2 1 1 1",
            "1 2 1 1",
            "1 1 1",
            "1 1 1 1 1",
            "x 1 1 1",
        ] {
            assert!(!same_identity(ids, 1));
        }
        assert!(!same_identity("0 0 0 0", 0));
        assert!(check_identity("", 1, 1).is_err());
        Ok(())
    }

    /// Missing procfs state, capabilities and ignored termination signals
    /// must stop installation before the worker handles input.
    #[test]
    fn supervision_cannot_inherit_privileges() -> Result<()> {
        let base = "CapInh: 0\nCapPrm: 0\nCapEff: 0\nCapAmb: 0\nTracerPid: 0\nSigIgn: 0";
        check_authority(base)?;
        for (index, _) in base.match_indices(": 0") {
            let mut denied = base.to_owned();
            denied.replace_range(index..index + 3, ": ffffffff");
            assert!(check_authority(&denied).is_err());
        }
        assert!(check_authority("CapInh: invalid").is_err());
        Ok(())
    }

    /// Exercise live descriptor discovery and the real v3 ruleset builder
    /// without restricting the test process or its coverage writer.
    #[test]
    fn live_rules_require_independent_directories() -> Result<()> {
        let work = std::env::current_dir()?;
        let root = Path::new("/");
        let file = std::fs::File::open(&work)?;
        assert!(inherited()?.contains(&file.as_raw_fd()));
        assert!(!separated(root, &work));
        assert!(!separated(&work, root));
        assert!(!separated(&work, &work.join("child")));
        assert!(!separated(&work.join("child"), &work));
        assert!(filesystem_rules(Some((&work, &work))).is_err());
        drop(filesystem_rules(None)?);
        drop(filesystem_rules(Some((
            Path::new("/usr"),
            Path::new("/tmp"),
        )))?);
        Ok(())
    }
}
