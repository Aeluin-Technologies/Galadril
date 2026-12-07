//! Canonical JSON encoding for signed replay and bounded Kafka delivery.

use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::ledger::LedgerError;

// A durable result must fit the Kafka publication frame on replay.
const RESULT_WIRE_BYTES: usize = 1_048_576;

/// Exact serialized bytes whose digest is bound by Gateway's replay
/// checkpoint.
pub struct ResultWire(String);

impl ResultWire {
    /// Serializes a completed result without transient authorization fields.
    ///
    /// # Errors
    ///
    /// Rejects authority fields, nonobjects, and results over the frame limit.
    pub fn new(result: &Value) -> Result<Self, LedgerError> {
        if !result.is_object() || has_transient_authority(result) {
            return Err(LedgerError::InvalidResult);
        }
        let wire = serde_json::to_string(result)
            .map_err(|_| LedgerError::InvalidResult)?;
        Self::from_stored(wire).map_err(|_| LedgerError::InvalidResult)
    }

    pub(crate) fn from_stored(wire: String) -> Result<Self, LedgerError> {
        if wire.is_empty() || wire.len() > RESULT_WIRE_BYTES {
            return Err(LedgerError::InvalidState);
        }
        Ok(Self(wire))
    }

    /// Returns the exact result bytes as UTF-8.
    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// Returns the SHA-256 digest of the bytes stored in the ledger.
    pub fn digest(&self) -> [u8; 32] {
        Sha256::digest(self.as_str().as_bytes()).into()
    }

    /// Decodes the wire without altering its preserved numeric types.
    ///
    /// # Errors
    ///
    /// Fails for invalid persisted JSON.
    pub fn decode(&self) -> Result<Value, LedgerError> {
        serde_json::from_str(self.as_str())
            .map_err(|_| LedgerError::InvalidState)
    }
}

pub(crate) fn has_transient_authority(result: &Value) -> bool {
    ["admission", "checkpoint", "replay_checkpoint"]
        .into_iter()
        .any(|field| result.get(field).is_some_and(|value| !value.is_null()))
}
