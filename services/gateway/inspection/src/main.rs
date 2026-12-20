//! One document per process. Only the exit code crosses the sandbox boundary.

mod formats;
#[cfg(target_os = "linux")]
mod kernel;

use std::io::Read;
use std::process::ExitCode;

use anyhow::{Context, Result, ensure};

const MAX_BYTES: u64 = 32 * 1024 * 1024;

fn run() -> Result<()> {
    #[cfg(target_os = "linux")]
    kernel::confine()?;
    #[cfg(not(target_os = "linux"))]
    anyhow::ensure!(cfg!(target_os = "linux"), "Linux isolation required");

    let mut input = Vec::new();
    std::io::stdin()
        .lock()
        .take(MAX_BYTES + 130)
        .read_to_end(&mut input)?;
    let (mime, bytes) = input.split_at(
        input
            .iter()
            .position(|byte| *byte == 0)
            .filter(|n| *n <= 128)
            .context("Missing MIME")?,
    );
    let bytes = bytes.get(1..).context("Missing content")?;
    ensure!((1..=MAX_BYTES).contains(&u64::try_from(bytes.len())?));
    formats::check(std::str::from_utf8(mime)?, bytes)
}

fn main() -> ExitCode {
    if run().is_ok() {
        ExitCode::SUCCESS
    } else {
        ExitCode::FAILURE
    }
}
