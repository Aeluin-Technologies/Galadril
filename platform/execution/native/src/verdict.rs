//! A read-only profile with no filesystem rights or output channel.
use anyhow::{Result, ensure};
use serde_json::{Value, json};

use crate::kernel::{Limits, guard_parent, install};

/// Construct the exact stdin-only policy independently of process mutation.
fn policy() -> Value {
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

    json!({"inspect":{"mismatch_action":"kill_process","match_action":"allow","filter":calls}})
}

/// Apply the verdict-only profile before reading a single byte.
///
/// # Errors
/// A missing parent, elevated UID or incomplete kernel policy aborts startup.
pub fn restrict_verdict(parent: i32) -> Result<()> {
    guard_parent(nix::unistd::Pid::from_raw(parent))?;
    let arch = std::env::consts::ARCH;
    ensure!(matches!(arch, "x86_64" | "aarch64"));
    install(
        &policy(),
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

#[cfg(test)]
mod tests {
    use anyhow::{Context, Result};
    use serde_json::Value;

    /// Every read must target stdin. No data channel can send a verdict body.
    #[test]
    fn only_a_bounded_input_channel_is_present() -> Result<()> {
        let policy = super::policy();
        assert!(!crate::kernel::compile(&policy, "inspect")?.is_empty());
        assert!(crate::kernel::compile(&policy, "sealed").is_err());
        let rules = policy
            .pointer("/inspect/filter")
            .and_then(Value::as_array)
            .context("missing filter")?;
        let mut reads = 0;
        for rule in rules {
            let name = rule
                .get("syscall")
                .and_then(Value::as_str)
                .context("missing name")?;
            assert!(!matches!(
                name,
                "write" |
                    "writev" |
                    "open" |
                    "openat" |
                    "socket" |
                    "execveat" |
                    "clone"
            ));
            if matches!(name, "read" | "readv") {
                assert_eq!(rule.pointer("/args/0/val"), Some(&Value::from(0)));
                reads += 1;
            }
        }
        assert_eq!(reads, 2);
        Ok(())
    }
}
