//! A read-only profile with no filesystem rights or output channel.
use anyhow::{Result, ensure};
use serde_json::{Value, json};

use crate::kernel::{Limits, guard_parent, install};

/// Apply the verdict-only profile before reading a single byte.
///
/// # Errors
/// A missing parent, elevated UID or incomplete kernel policy aborts startup.
pub fn restrict_verdict(parent: i32) -> Result<()> {
    guard_parent(nix::unistd::Pid::from_raw(parent))?;
    let arch = std::env::consts::ARCH;
    ensure!(matches!(arch, "x86_64" | "aarch64"));
    let mut calls: Vec<Value> = [
        "brk",
        "munmap",
        "mremap",
        "madvise",
        "futex",
        "getrandom",
        "clock_gettime",
        "rt_sigaction",
        "rt_sigprocmask",
        "rt_sigreturn",
        "restart_syscall",
        "sigaltstack",
        "exit",
        "exit_group",
        "sched_yield",
        "getpid",
        "gettid",
        "close",
    ]
    .iter()
    .map(|name| json!({"syscall":name}))
    .collect();
    crate::workspace::memory_rules(&mut calls);
    for call in ["read", "readv"] {
        calls.push(json!({"syscall":call,"args":[{"index":0,"type":"qword","op":"eq","val":0}]}));
    }

    install(
        &json!({
            "inspect":{"mismatch_action":"kill_process","match_action":"allow","filter":calls}
        }),
        "inspect",
        Limits {
            memory: 384 * 1024 * 1024,
            cpu: (6, 6),
            descriptors: 3,
            file: 0,
        },
        None,
        None,
    )
}
