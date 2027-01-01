//! Test-only structural commitment for an already authorized Vision study.
//!
//! The E2E caller resolves `platform/knowledge/receipts/check_vision` in
//! the main runfiles tree. Send one binary frame then close stdin. Each of
//! source, plan, report, roster and selection starts with its u32 big-endian
//! byte length. The only success output is the library's exact JSON.
//!
//! Trust stops at the occurrence profile. Row payloads, the serialized
//! plan and the report stay opaque. Vision checks semantics and time, while
//! the host owns authorization, provenance, roles and independent replay.
//! This process neither authenticates the source nor grants admission.
//!
//! Work is linear in input bytes with 30 fixed positions. Expect one
//! process startup and local hashing, with no network or model execution.
//! The caller owns the wall-clock deadline, including blocked pipes.

use std::io::{self, ErrorKind, Read, Write};
use std::process::ExitCode;

use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Occurrence};

#[cfg(test)]
mod tests;

const DOCUMENT_LIMIT: usize = 1 << 20;
const ROWS: usize = 30;
type Order = [Occurrence; ROWS];

fn length(input: &mut impl Read) -> io::Result<usize> {
    let mut raw = [0; 4];
    input.read_exact(&mut raw)?;
    usize::try_from(u32::from_be_bytes(raw))
        .map_err(|_| ErrorKind::InvalidData.into())
}

fn document(input: &mut impl Read) -> io::Result<Vec<u8>> {
    let bytes = length(input)?;
    if !(1..=DOCUMENT_LIMIT).contains(&bytes) {
        return Err(ErrorKind::InvalidData.into());
    }
    let mut value = vec![0; bytes];
    input.read_exact(&mut value)?;
    Ok(value)
}

fn order(input: &mut impl Read) -> io::Result<Order> {
    let mut ids = [[0; 32]; ROWS];
    let bytes = ids.as_flattened_mut();
    if length(input)? != bytes.len() {
        return Err(ErrorKind::InvalidData.into());
    }
    input.read_exact(bytes)?;
    Ok(ids)
}

/// Bind the original length prefix too, without decoding or normalizing
/// the Python serialization. The capture ordinal starts at zero.
fn verify(source: &[u8], roster: &Order) -> io::Result<()> {
    let mut records = source
        .strip_prefix(b"amarth.scalar.roster.v1\0")
        .ok_or(ErrorKind::InvalidData)?;
    for (index, expected) in (0_u64..).zip(roster) {
        let mut size = [0; 8];
        records.read_exact(&mut size)?;
        let bytes = usize::try_from(u64::from_be_bytes(size))
            .map_err(|_| ErrorKind::InvalidData)?;
        if bytes == 0 {
            return Err(ErrorKind::InvalidData.into());
        }
        let (payload, tail) = records
            .split_at_checked(bytes)
            .ok_or(ErrorKind::InvalidData)?;
        let computed: Occurrence = Sha256::new()
            .chain_update(b"vision.scalar.occurrence.v1\0")
            .chain_update(index.to_be_bytes())
            .chain_update(size)
            .chain_update(payload)
            .finalize()
            .into();
        if &computed != expected {
            return Err(ErrorKind::InvalidData.into());
        }
        records = tail;
    }
    if !records.is_empty() {
        return Err(ErrorKind::InvalidData.into());
    }
    Ok(())
}

fn check(mut input: impl Read) -> io::Result<Vec<u8>> {
    let source = document(&mut input)?;
    let plan = document(&mut input)?;
    let archive = document(&mut input)?;
    let roster = order(&mut input)?;
    let selection = order(&mut input)?;
    if selection != roster || input.read(&mut [0])? != 0 {
        return Err(ErrorKind::InvalidData.into());
    }
    verify(&source, &roster)?;
    Evidence {
        source: &source,
        plan: &plan,
        archive: &archive,
        roster: &roster,
        selection: &selection,
    }
    .canonical()
    .map_err(|_| ErrorKind::InvalidData.into())
}

fn run() -> io::Result<()> {
    let canonical = check(io::stdin().lock())?;
    let mut output = io::stdout().lock();
    output.write_all(&canonical)?;
    output.flush()
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}
