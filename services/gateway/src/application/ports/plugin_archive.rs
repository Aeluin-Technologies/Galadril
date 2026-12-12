//! Bounded transport and quarantine receipt for a declarative plugin archive.

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use serde::Serialize;
use sha2::{Digest, Sha256};

const MAX_ARCHIVE_BYTES: usize = 512 * 1024;
const MAX_BASE64_BYTES: usize = MAX_ARCHIVE_BYTES.div_ceil(3) * 4;
pub(crate) const MAX_PENDING_ARCHIVES: usize = 16;

/// Public outcomes for an authenticated quarantine submission.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum PluginArchiveError {
    Denied,
    Invalid,
    Quota,
    Unavailable,
}

/// A compressed archive within the Gateway's request size limit.
pub(crate) struct PluginArchive(Vec<u8>);

impl PluginArchive {
    pub(crate) fn decode(encoded: &str) -> Result<Self, PluginArchiveError> {
        if encoded.len() > MAX_BASE64_BYTES {
            return Err(PluginArchiveError::Invalid);
        }
        let bytes = STANDARD
            .decode(encoded)
            .map_err(|_| PluginArchiveError::Invalid)?;
        if bytes.len() > MAX_ARCHIVE_BYTES || !bytes.starts_with(b"PK\x03\x04")
        {
            return Err(PluginArchiveError::Invalid);
        }
        Ok(Self(bytes))
    }

    pub(crate) fn sha256(&self) -> String {
        format!("{:x}", Sha256::digest(&self.0))
    }

    pub(crate) fn into_bytes(self) -> Vec<u8> {
        self.0
    }
}

/// Registry receipt for an archive quarantined without granting execution.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct PluginArchiveReceipt {
    plugin_id: String,
    version: String,
    pub(crate) sha256: String,
}

impl PluginArchiveReceipt {
    pub(crate) fn confirm(
        plugin_id: String,
        version: String,
        sha256: String,
        input_digest: &str,
    ) -> Result<Self, PluginArchiveError> {
        if sha256 != input_digest {
            return Err(PluginArchiveError::Unavailable);
        }
        Self::from_registry(plugin_id, version, sha256)
    }

    pub(crate) fn from_registry(
        plugin_id: String,
        version: String,
        sha256: String,
    ) -> Result<Self, PluginArchiveError> {
        if sha256.len() != 64 ||
            !sha256.bytes().all(|byte| {
                byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
            }) ||
            plugin_id.len() > 64 ||
            !plugin_id
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_lowercase) ||
            !plugin_id.bytes().all(|byte| {
                byte.is_ascii_lowercase() ||
                    byte.is_ascii_digit() ||
                    matches!(byte, b'-' | b'_')
            }) ||
            !(1..=64).contains(&version.len()) ||
            !version.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() ||
                    matches!(byte, b'.' | b'-' | b'+' | b'_')
            })
        {
            return Err(PluginArchiveError::Unavailable);
        }
        Ok(Self {
            plugin_id,
            version,
            sha256,
        })
    }
}

#[async_trait::async_trait]
pub(crate) trait PluginArchiveQuarantine: Send + Sync {
    /// Reads the current tenant's bounded quarantine receipt inventory.
    async fn pending(
        &self,
        tenant: &str,
    ) -> Result<Vec<PluginArchiveReceipt>, PluginArchiveError>;

    /// Validates and places an archive in Registry quarantine for operator
    /// review.
    async fn quarantine(
        &self,
        tenant: &str,
        actor: &str,
        archive: PluginArchive,
    ) -> Result<PluginArchiveReceipt, PluginArchiveError>;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decoder_bounds_encoded_and_decoded_sizes() {
        let mut bytes = b"PK\x03\x04".to_vec();
        bytes.resize(MAX_ARCHIVE_BYTES, 0);
        assert!(PluginArchive::decode(&STANDARD.encode(&bytes)).is_ok());
        bytes.push(0);
        let oversized = STANDARD.encode(bytes);
        assert_eq!(oversized.len(), MAX_BASE64_BYTES);
        assert!(matches!(
            PluginArchive::decode(&oversized),
            Err(PluginArchiveError::Invalid)
        ));
        for invalid in [
            "",
            "%%%=",
            "data:application/zip;base64,UEsDBA==",
            "NTIzNA==",
        ] {
            assert!(matches!(
                PluginArchive::decode(invalid),
                Err(PluginArchiveError::Invalid)
            ));
        }
    }

    #[test]
    fn receipt_preserves_archive_identity_and_contains_no_storage_details()
    -> anyhow::Result<()> {
        let sha256 = "a".repeat(64);
        let receipt = PluginArchiveReceipt::confirm(
            "fixture".into(),
            "1.0.0".into(),
            sha256.clone(),
            &sha256,
        )
        .map_err(|_| anyhow::anyhow!("valid receipt rejected"))?;
        assert_eq!(
            serde_json::to_value(receipt)?,
            serde_json::json!({
                "pluginId": "fixture",
                "version": "1.0.0",
                "sha256": sha256,
            })
        );
        assert!(
            PluginArchiveReceipt::confirm(
                "fixture".into(),
                "1.0.0".into(),
                "b".repeat(64),
                &sha256,
            )
            .is_err()
        );
        assert!(
            PluginArchiveReceipt::confirm(
                "../wrong".into(),
                "1.0.0".into(),
                sha256.clone(),
                &sha256,
            )
            .is_err()
        );
        Ok(())
    }
}
