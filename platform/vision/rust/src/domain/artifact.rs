//! Immutable SHA-256 identity of an approved plugin artifact.

/// Lowercase hexadecimal SHA-256 digest used by the deployment and launcher.
#[derive(
    Clone, Debug, Eq, PartialEq, serde::Deserialize, serde::Serialize,
)]
#[serde(try_from = "String")]
pub struct ArtifactDigest(String);

/// The artifact does not carry a canonical SHA-256 digest.
#[derive(Clone, Copy, Debug, thiserror::Error)]
#[error("invalid artifact SHA-256 digest")]
pub struct InvalidArtifactDigest;

impl TryFrom<String> for ArtifactDigest {
    type Error = InvalidArtifactDigest;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        if is_canonical_sha256(&value) {
            Ok(Self(value))
        } else {
            Err(InvalidArtifactDigest)
        }
    }
}

impl ArtifactDigest {
    /// Returns the canonical digest for the launcher or wire adapter.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

pub(crate) fn is_canonical_sha256(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Digest computed from the exact published definition, distinct from an
/// artifact digest.
#[derive(Clone, Eq, PartialEq, serde::Serialize)]
#[serde(transparent)]
pub(crate) struct PublicationDigest(String);

impl PublicationDigest {
    pub(crate) fn from_bytes(bytes: [u8; 32]) -> Self {
        Self(hex::encode(bytes))
    }

    pub(crate) fn as_str(&self) -> &str {
        &self.0
    }
}
