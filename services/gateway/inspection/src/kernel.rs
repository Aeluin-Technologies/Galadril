//! Install a default-deny syscall allowlist before reading even the first
//! byte.

use anyhow::{Context, Result, ensure};
use nix::sys::resource::{Resource, setrlimit};
use serde_json::{Value, json};

pub(super) fn confine() -> Result<()> {
    nix::sys::prctl::set_pdeathsig(nix::sys::signal::Signal::SIGKILL)?;
    nix::sys::prctl::set_dumpable(false)?;
    nix::sys::prctl::set_no_new_privs()?;
    for (resource, limit) in [
        (Resource::RLIMIT_AS, 384 * 1024 * 1024),
        (Resource::RLIMIT_CPU, 6),
        (Resource::RLIMIT_FSIZE, 0),
        (Resource::RLIMIT_CORE, 0),
        (Resource::RLIMIT_NPROC, 0),
        (Resource::RLIMIT_NOFILE, 3),
    ] {
        setrlimit(resource, limit, limit)?;
    }
    let arch = std::env::consts::ARCH;
    ensure!(matches!(arch, "x86_64" | "aarch64"));
    let mut calls: Vec<Value> = [
        "brk",
        "mmap",
        "munmap",
        "mremap",
        "madvise",
        "mprotect",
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
    for call in ["read", "readv"] {
        calls.push(json!({"syscall":call,"args":[{"index":0,"type":"qword","op":"eq","val":0}]}));
    }
    let rules = serde_json::to_vec(&json!({
        "inspect":{"mismatch_action":"kill_process","match_action":"allow","filter":calls}
    }))?;
    let filters =
        seccompiler::compile_from_json(rules.as_slice(), arch.try_into()?)?;
    seccompiler::apply_filter(
        filters.get("inspect").context("Missing filter")?,
    )?;
    Ok(())
}
