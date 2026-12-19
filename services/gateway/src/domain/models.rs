//! Model credential ownership is independent of every plugin installation.
use anyhow::{Result, ensure};
use galadril_registry::domain::models::{
    Capability, ExecutionTarget, ModelPlan, Origin, ProviderConnection,
};
use sha2::{Digest, Sha256};

use super::plugin_vault::Handle;

/// Original documents stay inside Scribe's isolated preprocessor.
pub(crate) const PRIVACY_SLOT: &str = "document.privacy";

/// Privacy detection and generic model execution have disjoint placements.
/// A private encoder cannot be smuggled in via a secondary embedding route.
pub(crate) fn validate_placement(plan: &ModelPlan) -> Result<()> {
    let run = &plan.execution;
    ensure!(
        plan.query.as_ref().is_none_or(|route| {
            !matches!(route.target, ExecutionTarget::Private { .. }) &&
                route.execution.slot != PRIVACY_SLOT
        }),
        "Invalid query placement"
    );
    if let ExecutionTarget::Private { runtime, .. } = &plan.target {
        ensure!(
            run.slot == PRIVACY_SLOT &&
                run.capability == Capability::Scientific &&
                run.origin == Origin::Platform &&
                run.provider == "private" &&
                run.adapter == "gliner" &&
                runtime == "gliner" &&
                !run.remote_weights_unverified &&
                run.model == plan.definition.model &&
                plan.definition.capabilities == [Capability::Scientific] &&
                plan.definition.modalities == ["text"] &&
                plan.definition.input_schema == "private-sources" &&
                plan.definition.output_schema == "pseudonymized-text" &&
                plan.embedding_profile.is_none() &&
                plan.query.is_none(),
            "Invalid private deployment"
        );
    } else {
        ensure!(
            run.slot != PRIVACY_SLOT &&
                plan.definition.input_schema != "private-sources",
            "Private deployment required"
        );
    }
    Ok(())
}

/// Immutable Vault scope. A changed destination requires a new registration.
pub(crate) struct CredentialScope {
    pub tenant: String,
    pub digest: String,
    pub initial: Handle,
}

impl CredentialScope {
    /// Bind one provider connection to the tenant or platform administrator.
    ///
    /// # Errors
    /// Rejects invalid owners, connections and noncanonical handles.
    pub(crate) fn new(
        tenant: &str,
        platform: bool,
        connection: &ProviderConnection,
    ) -> Result<Self> {
        ensure!(
            super::validate_tenant_id(tenant)? == tenant,
            "Invalid owner"
        );
        connection.validate()?;
        let initial = Handle::parse(&connection.credential, 1)?;
        let bytes = serde_json::to_vec(&(
            "galadril.model-credential.v1",
            tenant,
            platform,
            connection,
        ))?;
        Ok(Self {
            tenant: tenant.to_owned(),
            digest: format!("{:x}", Sha256::digest(bytes)),
            initial,
        })
    }
}

/// Only validated serving knobs may enter the durable execution record.
#[derive(serde::Serialize)]
#[serde(transparent)]
pub(crate) struct ExecutionParameters(serde_json::Value);

impl ExecutionParameters {
    pub(crate) fn from_input(
        capability: Capability,
        input: &serde_json::Value,
    ) -> Result<Self> {
        use anyhow::Context as _;
        use serde_json::{Value, json};
        ensure!(input.is_object(), "Missing model request");
        let params = match capability {
            Capability::Generation => {
                let tokens = input
                    .get("max_tokens")
                    .map_or(Some(1024), Value::as_u64)
                    .context("Invalid token limit")?;
                let temperature = input
                    .get("temperature")
                    .map_or(Some(0.), Value::as_f64)
                    .context("Invalid temperature")?;
                ensure!(
                    (1..=131072).contains(&tokens) &&
                        (0.0..=2.0).contains(&temperature),
                    "Invalid generation settings"
                );
                json!({"max_tokens":tokens,"temperature":temperature})
            },
            Capability::Embedding => {
                let query = input
                    .get("query")
                    .map_or(Some(false), Value::as_bool)
                    .context("Invalid embedding role")?;
                let purpose = input
                    .get("purpose")
                    .map_or(Some("document"), Value::as_str)
                    .context("Missing embedding purpose")?;
                ensure!(
                    matches!(purpose, "document" | "entity"),
                    "Invalid embedding purpose"
                );
                json!({"query":query,"purpose":purpose})
            },
            Capability::Forecast => {
                let horizon = input
                    .get("horizon")
                    .and_then(Value::as_u64)
                    .filter(|v| (1..=4096).contains(v))
                    .context("Invalid horizon")?;
                json!({"horizon":horizon})
            },
            Capability::Transcription => {
                let format = input
                    .get("format")
                    .and_then(Value::as_str)
                    .filter(|v| matches!(*v, "wav" | "flac" | "mp3"))
                    .context("Invalid audio format")?;
                json!({"format":format})
            },
            Capability::Ocr => {
                let language = input
                    .get("language")
                    .filter(|v| !v.is_null())
                    .map(|v| {
                        v.as_str()
                            .filter(|s| {
                                s.len() <= 32 &&
                                    s.bytes().all(|b| {
                                        b.is_ascii_alphabetic() || b == b'-'
                                    })
                            })
                            .context("Invalid language")
                    })
                    .transpose()?;
                json!({"language":language})
            },
            Capability::Scientific |
            Capability::Reranking |
            Capability::Vision => json!({}),
        };
        Ok(Self(params))
    }
}
