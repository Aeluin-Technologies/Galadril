//! Canonical v1 identity shared with the Python pipeline contract.

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

/// Hashes compact UTF-8 JSON with recursively sorted keys and no floats.
/// A digest verifies content only. Operator approval remains independent.
///
/// # Errors
///
/// Fails for floating-point numbers or unencodable values.
pub fn canonical_sha256(value: &Value) -> Result<String> {
    let mut sorted = value.clone();
    sorted.sort_all_objects();
    ensure!(exact_numbers(&sorted), "Noncanonical embedding number");
    Ok(format!(
        "{:x}",
        Sha256::digest(serde_json::to_vec(&sorted)?)
    ))
}

fn exact_numbers(value: &Value) -> bool {
    match value {
        Value::Array(values) => values.iter().all(exact_numbers),
        Value::Object(fields) => fields.values().all(exact_numbers),
        Value::Number(number) => !number.is_f64(),
        _ => true,
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "String")]
pub(super) struct DigestId(String);

impl TryFrom<String> for DigestId {
    type Error = anyhow::Error;

    fn try_from(value: String) -> Result<Self> {
        ensure!(
            value.len() == 64 &&
                value
                    .bytes()
                    .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')),
            "Invalid SHA-256"
        );
        Ok(Self(value))
    }
}

impl DigestId {
    pub(super) fn as_str(&self) -> &str {
        &self.0
    }

    pub(super) fn verify(
        &self,
        record: &impl Serialize,
        field: &str,
    ) -> Result<()> {
        let mut value = serde_json::to_value(record)?;
        value
            .as_object_mut()
            .and_then(|object| object.remove(field))
            .context("Missing identity")?;
        ensure!(
            canonical_sha256(&value)? == self.0,
            "Embedding identity mismatch"
        );
        Ok(())
    }
}
