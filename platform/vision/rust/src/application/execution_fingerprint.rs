//! Stable fingerprints at the execution admission boundary.

use std::io::{self, Write};

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::ledger::LedgerError;

struct PayloadDigest(Sha256);

impl Write for PayloadDigest {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.0.update(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub(crate) fn payload_fingerprint(
    payload: &Map<String, Value>,
) -> Result<[u8; 32], LedgerError> {
    let mut digest = PayloadDigest(Sha256::new());
    serde_json::to_writer(&mut digest, payload)
        .map_err(|_| LedgerError::InvalidCommand)?;
    Ok(digest.0.finalize().into())
}

pub(crate) fn admission_fingerprint(
    admission: &str,
) -> Result<[u8; 32], LedgerError> {
    if admission.is_empty() ||
        admission.trim() != admission ||
        admission.chars().count() > 4096
    {
        return Err(LedgerError::InvalidCommand);
    }
    Ok(Sha256::digest(admission.as_bytes()).into())
}
