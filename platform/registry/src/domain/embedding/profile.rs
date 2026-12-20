//! Parse before use. Deserialization verifies both encoding directions and
//! the complete space contract even when the source is another service.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use serde::de::{Error, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};

use super::identity::DigestId;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Normalization {
    L2,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Metric {
    Cosine,
    L2,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Encoder {
    execution_id: DigestId,
    model: String,
    revision: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    artifact_sha256: Option<DigestId>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    remote_identity_sha256: Option<DigestId>,
    modalities: Vec<String>,
    preprocessing: String,
    tokenizer: String,
    pooling: String,
    normalization: Normalization,
    #[serde(deserialize_with = "parameters")]
    parameters: BTreeMap<String, String>,
    instruction: String,
}

// A map with a repeated name could resolve differently across runtimes.
fn parameters<'de, D: Deserializer<'de>>(
    input: D,
) -> Result<BTreeMap<String, String>, D::Error> {
    struct Parameters;

    impl<'input> Visitor<'input> for Parameters {
        type Value = BTreeMap<String, String>;

        fn expecting(
            &self,
            out: &mut std::fmt::Formatter<'_>,
        ) -> std::fmt::Result {
            out.write_str("unique encoding parameters")
        }

        fn visit_map<A: MapAccess<'input>>(
            self,
            mut map: A,
        ) -> Result<Self::Value, A::Error> {
            let mut values = BTreeMap::new();
            while let Some((key, value)) =
                map.next_entry::<String, String>()?
            {
                if values.len() >= 64 ||
                    key.len() > 64 ||
                    !bounded(&key) ||
                    !bounded(&value) ||
                    values.insert(key, value).is_some()
                {
                    return Err(A::Error::custom(
                        "Invalid encoding parameter",
                    ));
                }
            }
            Ok(values)
        }
    }

    input.deserialize_map(Parameters)
}

fn bounded(name: &str) -> bool {
    (1..=256).contains(&name.len()) && name.trim() == name
}

/// An exact artifact, preprocessing chain and invocation configuration.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "Encoder")]
pub struct EncoderProfile(Encoder);

impl TryFrom<Encoder> for EncoderProfile {
    type Error = anyhow::Error;

    fn try_from(value: Encoder) -> Result<Self> {
        ensure!(
            [
                &value.model,
                &value.revision,
                &value.preprocessing,
                &value.tokenizer,
                &value.pooling
            ]
            .into_iter()
            .all(|field| bounded(field)) &&
                value.instruction.len() <= 4096,
            "Invalid encoder contract"
        );
        ensure!(
            (1..=4).contains(&value.modalities.len()) &&
                value.modalities.is_sorted_by(|left, right| left < right) &&
                value.modalities.iter().all(|name| matches!(
                    name.as_str(),
                    "audio" | "image" | "text" | "video"
                )),
            "Invalid encoder modalities"
        );
        ensure!(
            value.artifact_sha256.is_some() !=
                value.remote_identity_sha256.is_some(),
            "Ambiguous encoder identity"
        );
        value.execution_id.verify(&value, "execution_id")?;
        Ok(Self(value))
    }
}

impl EncoderProfile {
    /// Full encoder fingerprint including input transformation and
    /// instruction.
    pub fn execution_id(&self) -> &str {
        self.0.execution_id.as_str()
    }

    /// Content digest of the exact execution assets, including tokenization.
    pub fn artifact_sha256(&self) -> Option<&str> {
        self.0.artifact_sha256.as_ref().map(DigestId::as_str)
    }

    /// Declarative provider identity. This never attests remote weights.
    pub fn remote_identity_sha256(&self) -> Option<&str> {
        self.0.remote_identity_sha256.as_ref().map(DigestId::as_str)
    }

    /// Logical model identity independent of its execution assets.
    pub fn model(&self) -> &str {
        &self.0.model
    }

    /// Revision approved for this artifact.
    pub fn revision(&self) -> &str {
        &self.0.revision
    }

    /// Strictly sorted, unique supported input modalities.
    pub fn modalities(&self) -> &[String] {
        &self.0.modalities
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Space {
    space_id: DigestId,
    version: u8,
    dimension: usize,
    metric: Metric,
    query: EncoderProfile,
    index: EncoderProfile,
}

/// One versioned compatibility decision. The two encoders may be asymmetric.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "Space")]
pub struct EmbeddingProfile(Space);

impl TryFrom<Space> for EmbeddingProfile {
    type Error = anyhow::Error;

    fn try_from(value: Space) -> Result<Self> {
        ensure!(
            (1..=4096).contains(&value.dimension) &&
                value.version ==
                    if value.query.remote_identity_sha256().is_some() ||
                        value.index.remote_identity_sha256().is_some()
                    {
                        2
                    } else {
                        1
                    },
            "Invalid embedding space"
        );
        for encoder in [&value.query, &value.index] {
            if let Some(size) = encoder.0.parameters.get("dimensions") {
                ensure!(
                    size == &value.dimension.to_string(),
                    "Encoder dimension mismatch"
                );
            }
        }
        value.space_id.verify(&value, "space_id")?;
        Ok(Self(value))
    }
}

impl EmbeddingProfile {
    /// Fingerprint of the metric, dimension and both complete encoder
    /// contracts.
    pub fn space_id(&self) -> &str {
        self.0.space_id.as_str()
    }

    /// Exact output dimension for both encoding directions.
    pub fn dimension(&self) -> usize {
        self.0.dimension
    }

    /// Distance function for comparisons within this space.
    pub fn metric(&self) -> &'static str {
        match self.0.metric {
            Metric::Cosine => "cosine",
            Metric::L2 => "l2",
        }
    }

    /// Approved query-side encoder.
    pub fn query(&self) -> &EncoderProfile {
        &self.0.query
    }

    /// Approved ingestion-side encoder.
    pub fn index(&self) -> &EncoderProfile {
        &self.0.index
    }

    /// Matches the observed runtime and artifact for the requested direction.
    pub fn verify_execution(
        &self,
        query: bool,
        execution_id: &str,
        artifact_sha256: Option<&str>,
        remote_identity_sha256: Option<&str>,
    ) -> bool {
        let encoder = if query { self.query() } else { self.index() };
        encoder.execution_id() == execution_id &&
            encoder.artifact_sha256() == artifact_sha256 &&
            encoder.remote_identity_sha256() == remote_identity_sha256
    }
}
