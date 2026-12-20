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

use std::env;
use std::ffi::{CString, OsString};
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::process::ExitCode;

use anyhow::{Context, Result, ensure};

struct LaunchOptions {
    layout: PathBuf,
    digest: String,
    parent: i32,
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
        parent,
        args,
    })
}

fn main() -> ExitCode {
    let Ok(options) = launch_options() else {
        eprintln!("isolated plugin launch arguments rejected");
        return ExitCode::FAILURE;
    };
    match galadril_native::launch(
        &options.layout,
        &options.digest,
        options.parent,
        &options.args,
    ) {
        Ok(replaced) => match replaced {},
        Err(_) => {
            eprintln!(
                "isolated plugin supervisor, kernel or artifact rejected"
            );
            ExitCode::FAILURE
        },
    }
}
