//! Validated opaque command credentials. Gateway remains the authority on
//! scope and signatures.

use serde::{Deserialize, Serialize};

#[derive(Debug, thiserror::Error)]
#[error("invalid command evidence")]
pub(crate) struct InvalidEvidence;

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
