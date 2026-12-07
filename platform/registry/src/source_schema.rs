//! Identity of a self-contained Avro document selected by a source release.

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

/// Registry-owned field in a compiled source definition.
pub const SOURCE_SCHEMA_FIELD: &str = "source_schema";
/// Maximum UTF-8 bytes for an installed source schema document.
pub const MAX_SOURCE_SCHEMA_BYTES: usize = 1_048_576;

/// Immutable Avro fullname and normalized document digest for a source.
///
/// This identity does not authorize or install a release. The producer and
/// reader must separately compile the schema and enforce release admission.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(try_from = "SourceSchemaWire")]
pub struct SourceSchema {
    fullname: String,
    sha256: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SourceSchemaWire {
    fullname: String,
    sha256: String,
}

impl TryFrom<SourceSchemaWire> for SourceSchema {
    type Error = anyhow::Error;

    fn try_from(wire: SourceSchemaWire) -> Result<Self> {
        ensure!(
            wire.fullname.len() <= 256 &&
                wire.fullname.split('.').all(valid_name) &&
                wire.sha256.len() == 64 &&
                wire.sha256.bytes().all(|byte| {
                    byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
                }),
            "Invalid source schema identity"
        );
        Ok(Self {
            fullname: wire.fullname,
            sha256: wire.sha256,
        })
    }
}

impl SourceSchema {
    /// Derives the identity from a bounded Avro JSON record.
    ///
    /// Hashes compact JSON with recursively sorted object keys. Array order,
    /// defaults, logical types and other schema attributes remain significant.
    /// This is independent of Avro parsing canonical form.
    ///
    /// # Errors
    ///
    /// Rejects oversized or malformed JSON and invalid root record identities.
    pub fn from_avro_json(bytes: &[u8]) -> Result<Self> {
        ensure!(
            bytes.len() <= MAX_SOURCE_SCHEMA_BYTES,
            "Source schema exceeds byte limit"
        );
        let mut document: Value = serde_json::from_slice(bytes)
            .context("Invalid source schema JSON")?;
        ensure!(
            document.get("type").and_then(Value::as_str) == Some("record"),
            "Source schema root must be a record"
        );
        let name = document
            .get("name")
            .and_then(Value::as_str)
            .context("Source schema record name is missing")?;
        let fullname = match document.get("namespace") {
            Some(Value::String(namespace))
                if !namespace.is_empty() && !name.contains('.') =>
            {
                format!("{namespace}.{name}")
            },
            Some(Value::String(_)) | None => name.to_owned(),
            Some(_) => anyhow::bail!("Invalid source schema namespace"),
        };
        document.sort_all_objects();
        let sha256 =
            format!("{:x}", Sha256::digest(serde_json::to_vec(&document)?));
        Self::try_from(SourceSchemaWire { fullname, sha256 })
    }

    /// Returns the namespace-qualified Avro record name.
    pub fn fullname(&self) -> &str {
        &self.fullname
    }

    /// Returns the digest in lowercase SHA-256 hexadecimal form.
    pub fn sha256(&self) -> &str {
        &self.sha256
    }
}

fn valid_name(segment: &str) -> bool {
    let mut bytes = segment.bytes();
    bytes
        .next()
        .is_some_and(|byte| byte.is_ascii_alphabetic() || byte == b'_') &&
        bytes.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}

#[cfg(test)]
#[path = "source_schema_tests.rs"]
mod tests;
