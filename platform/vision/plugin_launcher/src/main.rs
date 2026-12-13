//! Runs an operator-approved native plugin as one supervised Linux process.
#![forbid(
    clippy::cast_possible_wrap,
    clippy::cast_sign_loss,
    clippy::indexing_slicing,
    clippy::string_slice,
    clippy::mem_forget,
    clippy::disallowed_methods,
    clippy::disallowed_types
)]
#![forbid(unsafe_code)]

mod artifact;
mod kernel;

use std::env;
use std::ffi::{CString, OsString};
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::process::ExitCode;

use anyhow::{Context, Result, ensure};
use nix::unistd::Pid;

struct LaunchOptions {
    layout: PathBuf,
    digest: String,
    parent: Pid,
    args: Vec<CString>,
}

fn value(
    arguments: &mut impl Iterator<Item = OsString>,
    expected_flag: &str,
) -> Result<OsString> {
    ensure!(
        arguments
            .next()
            .as_deref()
            .is_some_and(|flag| flag == expected_flag),
        "Missing launcher option"
    );
    arguments.next().context("Missing launcher option value")
}

fn launch_options() -> Result<LaunchOptions> {
    let mut arguments = env::args_os().skip(1);
    let layout = PathBuf::from(value(&mut arguments, "--layout")?);
    let digest = value(&mut arguments, "--artifact-sha256")?
        .into_string()
        .map_err(|_| anyhow::anyhow!("Invalid OCI digest"))?;
    let parent = value(&mut arguments, "--parent-pid")?
        .to_str()
        .context("Invalid supervisor PID")?
        .parse()?;
    ensure!(
        arguments.next().as_deref().is_some_and(|flag| flag == "--"),
        "Expected plugin argument separator"
    );
    let mut args = vec![c"galadril-plugin".to_owned()];
    for argument in arguments.take(33) {
        ensure!(
            args.len() <= 32 && argument.len() <= 4096,
            "Plugin arguments exceed limits"
        );
        args.push(CString::new(argument.as_bytes())?);
    }
    Ok(LaunchOptions {
        layout,
        digest,
        parent: Pid::from_raw(parent),
        args,
    })
}

fn main() -> ExitCode {
    let Ok(options) = launch_options() else {
        eprintln!("isolated plugin launch arguments rejected");
        return ExitCode::FAILURE;
    };
    if kernel::verify_parent(options.parent).is_err() {
        eprintln!("isolated plugin supervisor rejected");
        return ExitCode::FAILURE;
    }
    let Ok(bytes) =
        artifact::verified_executable(&options.layout, &options.digest)
    else {
        eprintln!("isolated plugin artifact rejected");
        return ExitCode::FAILURE;
    };
    match kernel::replace_child(&bytes, &options.args) {
        Ok(replaced) => match replaced {},
        Err(_) => {
            eprintln!("isolated plugin kernel restrictions or exec rejected");
            ExitCode::FAILURE
        },
    }
}
