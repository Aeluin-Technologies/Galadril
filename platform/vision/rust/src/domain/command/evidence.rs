//! Validated opaque command credentials. Gateway remains the authority on
//! scope and signatures.

use serde::{Deserialize, Serialize};

#[derive(Debug, thiserror::Error)]
#[error("invalid command evidence")]
/// Invalid representation of an opaque command credential.
pub struct InvalidEvidence;

macro_rules! evidence {
    ($name:ident, $validate:ident, $description:literal) => {
        #[doc = $description]
        #[derive(Clone, Deserialize, Serialize)]
        #[serde(try_from = "String")]
        pub(crate) struct $name(String);

        impl TryFrom<String> for $name {
            type Error = InvalidEvidence;

            fn try_from(value: String) -> Result<Self, Self::Error> {
                if $validate(&value) {
                    Ok(Self(value))
                } else {
                    Err(InvalidEvidence)
                }
            }
        }

        impl $name {
            pub(crate) fn as_str(&self) -> &str {
                &self.0
            }
        }
    };
}

evidence!(
    AdmissionHandle,
    valid_admission_handle,
    "Opaque handle to a live Gateway admission."
);
evidence!(
    LineageProof,
    valid_lineage_proof,
    "Opaque signed handoff requiring verification by Gateway."
);

pub(crate) fn valid_admission_handle(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 4096 &&
        !value.chars().any(|character| {
            character.is_whitespace() || character.is_control()
        })
}

fn valid_lineage_proof(value: &str) -> bool {
    !value.is_empty() && value.len() <= 65_536
}

/// Opaque evidence sealing a durable result. Gateway verifies its signature.
#[derive(Clone)]
pub struct ResultCheckpoint(String);

impl ResultCheckpoint {
    /// Parses stored checkpoint text without granting execution authority.
    /// # Errors
    /// Rejects empty, oversized or NUL-containing checkpoint text.
    pub fn parse(value: String) -> Result<Self, InvalidEvidence> {
        if valid_checkpoint(&value) {
            Ok(Self(value))
        } else {
            Err(InvalidEvidence)
        }
    }

    /// Returns checkpoint bytes for persistence or Gateway verification.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

pub(crate) fn valid_checkpoint(value: &str) -> bool {
    !value.is_empty() && value.len() <= 65_536 && !value.contains('\0')
}

/// The bounded admission text whose exact spelling is bound to staging.
pub struct StagingAdmission<'a>(&'a str);

impl<'a> StagingAdmission<'a> {
    /// Validates the admission text used by the durable result store.
    /// # Errors
    /// Rejects empty, untrimmed or oversized admission text.
    pub fn parse(value: &'a str) -> Result<Self, InvalidEvidence> {
        if !value.is_empty() &&
            value.trim() == value &&
            value.chars().count() <= 4096
        {
            Ok(Self(value))
        } else {
            Err(InvalidEvidence)
        }
    }

    /// Returns the original text so the adapter can fingerprint it.
    #[must_use]
    pub const fn as_str(&self) -> &'a str {
        self.0
    }
}
