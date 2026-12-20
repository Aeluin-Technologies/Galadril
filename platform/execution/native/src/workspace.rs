//! Public read-only runtime and one private, writable workspace.
use anyhow::Result;
use serde_json::{Value, json};

pub const CPU_SOFT_SECONDS: u64 = 40;
pub const CPU_HARD_SECONDS: u64 = 45;
pub const MEMORY_BYTES: u64 = 1024 * 1024 * 1024;
pub const FILE_BYTES: u64 = 32 * 1024 * 1024;
pub const FILE_DESCRIPTORS: u64 = 64;
pub const WALL_SECONDS: u64 = 60;

const COMMON_SYSCALLS: &[&str] = &[
    "read",
    "write",
    "readv",
    "writev",
    "pread64",
    "pwrite64",
    "close",
    "close_range",
    "lseek",
    "fcntl",
    "ioctl",
    "dup",
    "dup3",
    "openat",
    "faccessat",
    "faccessat2",
    "fstat",
    "newfstatat",
    "statx",
    "statfs",
    "fstatfs",
    "readlinkat",
    "getdents64",
    "getcwd",
    "chdir",
    "mmap",
    "mprotect",
    "munmap",
    "mremap",
    "madvise",
    "brk",
    "msync",
    "fsync",
    "fdatasync",
    "ftruncate",
    "truncate",
    "mkdirat",
    "unlinkat",
    "renameat",
    "renameat2",
    "fchmod",
    "umask",
    "utimensat",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "sigaltstack",
    "set_tid_address",
    "set_robust_list",
    "rseq",
    "futex",
    "getpid",
    "getppid",
    "gettid",
    "getuid",
    "geteuid",
    "getgid",
    "getegid",
    "getgroups",
    "uname",
    "sysinfo",
    "getrandom",
    "clock_gettime",
    "gettimeofday",
    "nanosleep",
    "clock_nanosleep",
    "sched_getaffinity",
    "sched_yield",
    "exit",
    "exit_group",
    "restart_syscall",
];

/// Uses architecture-specific syscall tables without a native C resolver.
///
/// # Errors
///
/// Rejects architectures for which no worker policy has been defined.
pub fn seccomp_policy(architecture: &str) -> Result<Value> {
    let extra: &[&str] = match architecture {
        "x86_64" => &[
            "open",
            "access",
            "stat",
            "lstat",
            "dup2",
            "readlink",
            "mkdir",
            "unlink",
            "rename",
            "getrlimit",
            "time",
            "arch_prctl",
        ],
        "aarch64" => &[],
        _ => anyhow::bail!("Unsupported worker architecture"),
    };
    let mut filter: Vec<Value> = COMMON_SYSCALLS
        .iter()
        .chain(extra)
        .map(|name| json!({"syscall": name}))
        .collect();
    filter.push(json!({"syscall":"prlimit64","args":[
        {"index":0,"type":"qword","op":"eq","val":0},
        {"index":2,"type":"qword","op":"eq","val":0}
    ]}));
    Ok(
        json!({"engine":{"mismatch_action":"kill_process","match_action":"allow","filter":filter}}),
    )
}
