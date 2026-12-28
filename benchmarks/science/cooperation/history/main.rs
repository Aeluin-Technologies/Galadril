//! Single-use offline ESKG peer for two independent synthetic audit counts.

mod archive;
mod authority;
#[cfg(test)]
mod tests;

use std::io::{self, Read, Write};
use std::process::ExitCode;

use archive::Archive;
use eskg_core::Error;
use sha2::{Digest, Sha256};

/// One pre-outcome audit of exactly 32 records.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Errors(u8);

impl Errors {
    fn parse(raw: &str) -> Result<Self, Error> {
        let n = raw.parse::<u8>().map_err(|_| Error::InvalidTuple)?;
        if n > 32 || n.to_string() != raw {
            return Err(Error::InvalidTuple);
        }
        Ok(Self(n))
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Counts {
    left: Errors,
    right: Errors,
}

impl Counts {
    fn parse(frame: &str) -> Result<Self, Error> {
        let (left, right) = frame
            .strip_suffix('\n')
            .and_then(|row| row.split_once('\t'))
            .ok_or(Error::InvalidTuple)?;
        Ok(Self {
            left: Errors::parse(left)?,
            right: Errors::parse(right)?,
        })
    }
}

/// Both readings must be released from the same atomic publication.
#[derive(Debug, Eq, PartialEq)]
struct Receipt {
    cut: u64,
    counts: Counts,
}

impl Receipt {
    fn encode(&self) -> String {
        let left = self.counts.left.0;
        let right = self.counts.right.0;
        let digest = Sha256::new()
            .chain_update(b"galadril/audit/v1\0")
            .chain_update(self.cut.to_be_bytes())
            .chain_update(b"left\0")
            .chain_update([left])
            .chain_update(b"right\0")
            .chain_update([right])
            .finalize();
        format!("{left}\t{right}\t{digest:x}\n")
    }
}

fn answer(frame: &str) -> Result<String, Error> {
    let history =
        Archive::new(Counts::parse(frame)?, Counts::parse("32\t0\n")?)?;
    Ok(history.read(3, 1, None)?.encode())
}

fn run() -> Result<(), Error> {
    let mut frame = String::new();
    // Six bytes suffice for two two-digit counts, tab and LF. Reading one
    // extra byte rejects a trailing record without buffering the stream.
    io::stdin()
        .lock()
        .take(7)
        .read_to_string(&mut frame)
        .map_err(|_| Error::InvalidTuple)?;
    let reply = answer(&frame)?;
    io::stdout()
        .lock()
        .write_all(reply.as_bytes())
        .map_err(|_| Error::Unavailable)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}
