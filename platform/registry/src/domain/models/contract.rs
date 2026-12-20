//! Declarative contracts. Adapter identifiers are data, never import paths.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};

/// Independently bindable operations.
#[derive(
    Clone, Copy, Debug, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize,
)]
#[serde(rename_all = "snake_case")]
pub enum Capability {
    /// Text or structured completion.
    Generation,
    /// Vector production for a qualified encoder pair.
    Embedding,
    /// Relevance scores for a candidate sequence.
    Reranking,
    /// Visual understanding.
    Vision,
    /// Recognition of text in a document.
    Ocr,
    /// Audio to text.
    Transcription,
    /// Time series prediction.
    Forecast,
    /// Typed domain-specific numerical inference.
    Scientific,
}

/// Declared input and output contracts, independent of placement.
#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ModelDefinition {
    /// Stable profile-local identifier.
    pub id: String,
    /// Provider or runtime model identifier.
    pub model: String,
    /// Distinct supported operations.
    pub capabilities: Vec<Capability>,
    /// Canonical sorted input modalities.
    pub modalities: Vec<String>,
    /// Versioned request schema.
    pub input_schema: String,
    /// Versioned response schema.
    pub output_schema: String,
    /// Upper bound on a single batch.
    pub max_batch: u16,
    /// Context limit in adapter-defined units.
    pub context: u32,
    /// Whether incremental output is supported.
    pub streaming: bool,
    /// Supported partition strategy.
    pub partition: String,
    /// Supported result aggregation strategy.
    pub composition: String,
}

/// Immutable local assets staged by a trusted runtime.
#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ModelArtifact {
    /// Immutable artifact revision.
    pub version: String,
    /// License identifier.
    pub license: String,
    /// Runtime asset SHA-256.
    pub weights: String,
    /// Tokenizer SHA-256.
    pub tokenizer: String,
    /// Preprocessing SHA-256.
    pub preprocessing: String,
}

/// Credential scheme required by one connection.
#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Authentication {
    /// HTTP Bearer token.
    Bearer,
    /// Protocol-defined API key header.
    ApiKey,
    /// HTTP Basic credentials over TLS.
    Basic,
    /// Client certificate and key for mutual TLS.
    Mtls,
}

/// Endpoint and opaque credential handle scoped by the owning profile.
#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ProviderConnection {
    /// Stable profile-local identifier.
    pub id: String,
    /// Provider identity.
    pub provider: String,
    /// Protocol adapter identifier.
    pub protocol: String,
    /// Canonical HTTPS destination.
    pub endpoint: String,
    /// Authentication scheme.
    pub auth: Authentication,
    /// Vault reference, never a secret.
    pub credential: String,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Target {
    Private {
        runtime: String,
        artifact: ModelArtifact,
    },
    Remote {
        connection: String,
    },
    Ray {
        runtime: String,
        artifact: ModelArtifact,
        cpus: u16,
        gpus: u16,
    },
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ModelDeployment {
    /// Stable profile-local identifier.
    pub id: String,
    pub definition: String,
    pub revision: String,
    pub available: bool,
    pub target: Target,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ModelBinding {
    pub capability: Capability,
    pub slot: Option<String>,
    pub deployment: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub query_deployment: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub embedding_profile: Option<crate::domain::embedding::EmbeddingProfile>,
}

pub(crate) fn name(value: &str) -> bool {
    (1..=128).contains(&value.len()) &&
        value
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphanumeric) &&
        value.bytes().all(|b| {
            b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.')
        })
}

pub(crate) fn digest(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|b| matches!(b, b'a'..=b'f' | b'0'..=b'9'))
}

pub(super) const PRIVATE_SLOT: &str = "document.privacy";

impl ModelDefinition {
    pub(super) fn validate_private(&self, runtime: &str) -> Result<()> {
        self.validate_local_name()?;
        ensure!(
            runtime == "gliner" &&
                !self.streaming &&
                self.capabilities == [Capability::Scientific] &&
                self.modalities == ["text"] &&
                self.input_schema == "private-sources" &&
                self.output_schema == "pseudonymized-text",
            "Invalid private detector"
        );
        Ok(())
    }

    pub(super) fn validate_external(&self) -> Result<()> {
        ensure!(
            self.input_schema != "private-sources",
            "Private sources require operator isolation"
        );
        Ok(())
    }

    /// Validate an opaque provider identifier at discovery and admission.
    /// Names may contain namespace separators and fine-tuning labels. They
    /// are data in a provider request, never filesystem paths or URLs.
    #[must_use]
    pub fn valid_provider_model(value: &str) -> bool {
        (1..=256).contains(&value.len()) &&
            value.bytes().all(|b| {
                b.is_ascii_alphanumeric() ||
                    matches!(b, b'-' | b'_' | b'.' | b'/' | b':')
            }) &&
            value
                .split('/')
                .all(|segment| !matches!(segment, "" | "." | ".."))
    }

    pub(super) fn validate_local_name(&self) -> Result<()> {
        ensure!(self.model.split('/').all(name), "Invalid local model name");
        Ok(())
    }

    pub(super) fn validate(&self) -> Result<()> {
        ensure!(
            [
                self.input_schema.as_str(),
                &self.output_schema,
                &self.composition,
                &self.partition
            ]
            .into_iter()
            .all(name) &&
                Self::valid_provider_model(&self.model) &&
                (1..=4096).contains(&self.max_batch) &&
                self.context > 0 &&
                !self.capabilities.is_empty() &&
                self.capabilities
                    .iter()
                    .collect::<std::collections::BTreeSet<_>>()
                    .len() ==
                    self.capabilities.len() &&
                (1..=32).contains(&self.modalities.len()) &&
                self.modalities.iter().all(|value| name(value)) &&
                self.modalities.is_sorted_by(|left, right| left < right),
            "Invalid model definition"
        );
        Ok(())
    }
}

impl ModelArtifact {
    pub(crate) fn validate(&self) -> Result<()> {
        ensure!(
            name(&self.version) &&
                name(&self.license) &&
                digest(&self.weights) &&
                digest(&self.tokenizer) &&
                digest(&self.preprocessing),
            "Invalid model artifact"
        );
        Ok(())
    }
}

impl ProviderConnection {
    /// Network admission additionally requires authorized, pinned DNS answers
    /// and TLS verification by the outbound adapter on every connection.
    ///
    /// # Errors
    /// Rejects invalid identifiers, destinations and credential references.
    pub fn validate(&self) -> Result<()> {
        ensure!(name(&self.id), "Invalid connection identifier");
        let url = reqwest::Url::parse(&self.endpoint)?;
        let host = url
            .domain()
            .ok_or_else(|| anyhow::anyhow!("DNS name required"))?;
        ensure!(
            name(&self.provider) &&
                name(&self.protocol) &&
                uuid::Uuid::try_parse(&self.credential)?.to_string() ==
                    self.credential &&
                url.scheme() == "https" &&
                url.username().is_empty() &&
                url.password().is_none() &&
                url.fragment().is_none() &&
                url.query().is_none() &&
                self.endpoint.len() <= 1024 &&
                !self.endpoint.contains(['@', '%', '\\']) &&
                url.as_str().trim_end_matches('/') ==
                    self.endpoint.trim_end_matches('/') &&
                host.contains('.') &&
                host.split('.').all(|label| name(label) &&
                    !label.contains('_') &&
                    !label.ends_with('-') &&
                    label.len() <= 63) &&
                ![".localhost", ".local", ".internal", ".svc", ".arpa"]
                    .iter()
                    .any(|suffix| host.ends_with(suffix)) &&
                url.path()
                    .split('/')
                    .filter(|part| !part.is_empty())
                    .all(name),
            "Invalid provider connection"
        );
        Ok(())
    }
}

/// A logical operation requested by a plugin or pipeline. A declaration
/// cannot grant execution authority or choose the serving provider.
#[derive(Clone, Debug, Deserialize, Serialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ModelRequirement {
    /// Tenant-local binding selector.
    #[serde(deserialize_with = "parse_slot")]
    pub slot: String,
    /// Expected operation and output contract.
    pub capability: Capability,
}

fn parse_slot<'de, D: serde::Deserializer<'de>>(
    input: D,
) -> Result<String, D::Error> {
    let slot = String::deserialize(input)?;
    if !name(&slot) {
        return Err(serde::de::Error::custom("Invalid model slot"));
    }
    Ok(slot)
}
