//! Single-use fixture for point-in-time ESKG claim delivery.
//!
//! The complete ASCII batch is the synthetic authority. This process has
//! no external policy, storage, inference or production admission powers.

use std::io::{self, Read, Write};
use std::process::ExitCode;

use eskg_core::{Error, Kind, Ref};

mod archive;
mod authority;
mod binding;
#[cfg(test)]
mod tests;
mod wire;

const TENANT: &str = "synthetic";
const DOMAIN: &str = "causal_memory";
const LIMIT: usize = 16_384;

fn pin(kind: Kind, key: &str, generation: u64) -> Result<Ref, Error> {
    Ref::new(TENANT, DOMAIN, kind, key, &generation.to_string())
}

fn answer(frame: &str) -> Result<String, Error> {
    let batch = wire::Batch::parse(frame)?;
    archive::deliver(&batch)
}

fn run() -> Result<(), ExitCode> {
    let unavailable = ExitCode::from(2);
    let mut frame = Vec::new();
    io::stdin()
        .lock()
        .take(16_385)
        .read_to_end(&mut frame)
        .map_err(|_| unavailable)?;
    let raw = std::str::from_utf8(&frame).map_err(|_| ExitCode::FAILURE)?;
    let result = answer(raw).map_err(|_| ExitCode::FAILURE)?;
    let mut output = io::stdout().lock();
    output
        .write_all(result.as_bytes())
        .and_then(|()| output.flush())
        .map_err(|_| unavailable)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(status) => status,
    }
}
