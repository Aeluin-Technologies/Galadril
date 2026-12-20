//! Validate the release approval produced by the Utils packaging command.

use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_registry::capabilities::ExecutableCapabilityCatalog;
use galadril_registry::domain::Registry;
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::executable_capability_release::Binding;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use galadril_registry::proto::{
    ExecutableCapabilityState, ResolveExecutableCapabilityRequest,
    SetExecutableCapabilityActivationRequest,
};
use serde_json::{Value, json};
use tonic::Request;

#[path = "support/memory.rs"]
mod memory;

#[tokio::test]
async fn packaged_utils_approval_activates_the_source_and_frontend()
-> Result<()> {
    let catalog = ExecutableCapabilityCatalog::parse(&std::fs::read(
        "plugins/tests/utils-approval.json",
    )?)?;
    let registry = Registry::new(memory::MemoryStore::default())
        .with_executable_capability_catalog(catalog);
    registry.put_tenant("tenant_a").await?;
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7; 32])?;
    let activate = async |id: &str| {
        let mut resolve = Request::new(ResolveExecutableCapabilityRequest {
            tenant_id: "tenant_a".into(),
            capability_id: id.into(),
            capability_version: Some("1.1.0".into()),
        });
        resolve
            .metadata_mut()
            .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
        let approved = service
            .resolve_executable_capability(resolve)
            .await?
            .into_inner();
        let mut request =
            Request::new(SetExecutableCapabilityActivationRequest {
                tenant_id: "tenant_a".into(),
                capability_id: id.into(),
                capability_version: "1.1.0".into(),
                desired_state: ExecutableCapabilityState::Active.into(),
                expected_release_sha256: approved.release_sha256,
                actor_id: "approved-operator".into(),
                ..Default::default()
            });
        request
            .metadata_mut()
            .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
        let active = service
            .set_executable_capability_activation(request)
            .await?
            .into_inner();
        assert_eq!(active.state, ExecutableCapabilityState::Active as i32);
        Ok::<_, anyhow::Error>(active)
    };
    let active = activate("utils.input.email").await?;
    let release = active.release.context("Missing approved Utils release")?;
    let Some(Binding::Source(source)) = release.binding else {
        anyhow::bail!("Expected a source binding");
    };
    assert_eq!(source.artifact_sha256, "a".repeat(64));
    assert_eq!(source.schema_path, "schemas/avro/email.avsc");
    assert_eq!(source.parser, "json");
    assert_eq!(source.source_kind, "email");
    let frontend: Value = serde_json::from_str(
        &release.frontend_json.context("Missing frontend metadata")?,
    )?;
    assert!(frontend.get("artifact_sha256").is_none());
    assert!(frontend.pointer("/entries/0/renderer").is_none());
    assert_eq!(
        frontend.pointer("/entries/0/route"),
        Some(&json!("/settings/email"))
    );
    assert_eq!(
        frontend.pointer("/business_context/ontology_id"),
        Some(&json!("communication.mail"))
    );
    assert_eq!(
        frontend.pointer("/business_context/vault/0/kind"),
        Some(&json!("credential"))
    );
    let marketplace: Value = serde_json::from_str(
        &active
            .marketplace_json
            .context("Missing marketplace metadata")?,
    )?;
    assert_eq!(marketplace.get("origin"), Some(&json!("official")));
    assert_eq!(
        marketplace.get("publisher"),
        Some(&json!("Aeluin Technologies"))
    );
    assert_eq!(marketplace.get("configurationRequired"), Some(&json!(true)));
    assert_eq!(
        marketplace.pointer("/installation/outputs/0"),
        Some(&json!("Messages with separately authorized attachments"))
    );
    for kind in ["message", "attachment"] {
        let key = format!("{kind}_observation");
        let proposed = activate(&format!("utils.algorithm.{key}")).await?;
        let worker = proposed.release.context("Missing proposal release")?;
        let Some(Binding::AlgorithmProposal(binding)) = worker.binding else {
            anyhow::bail!("Expected a proposal binding");
        };
        assert_eq!(binding.artifact_sha256, "b".repeat(64));
        assert_eq!(
            binding.input_path,
            format!("record.raw_payload.metadata.{kind}_projection_v1")
        );
        assert_eq!(binding.output_key, key);
        assert!(worker.frontend_json.is_none());
    }
    Ok(())
}

#[test]
fn approved_email_source_keeps_attachments_out_of_intake() -> Result<()> {
    use galadril_registry::domain::ingestion::PublishedIngestion;
    let source: Value = serde_json::from_slice(&std::fs::read(
        "plugins/tests/utils-ingestion.json",
    )?)?;
    let catalog: Value = serde_json::from_slice(&std::fs::read(
        "plugins/tests/utils-approval.json",
    )?)?;
    let approved = catalog
        .get("capabilities")
        .and_then(Value::as_array)
        .and_then(|entries| {
            entries.iter().find(|entry| {
                entry.get("capability_id") == source.get("capability_id")
            })
        })
        .context("missing source approval")?;
    assert_eq!(
        source.get("capability_version"),
        approved.get("capability_version")
    );
    let release: galadril_registry::source_release::SourceRelease =
        serde_json::from_value(
            approved
                .get("source_binding")
                .context("source binding")?
                .clone(),
        )?;
    let mut compiled = source.clone();
    release.compile_source(&mut compiled)?;
    let definition = json!({
        "sources":[compiled],
        "pipeline":[{"step":"message","type":"algorithm","input_from":["mail"],
            "capability_id":"utils.algorithm.message_observation",
            "capability_version":"1.1.0",
            "params":{"gol_transfer_symbol_key":"communication.mail::Message"}}]
    });
    let routes = PublishedIngestion::from_pipeline(
        "mailbox",
        &"a".repeat(40),
        &definition,
    )?;
    let mut missing = definition.clone();
    missing
        .pointer_mut("/pipeline/0/params")
        .and_then(Value::as_object_mut)
        .context("consumer params")?
        .remove("gol_transfer_symbol_key");
    assert!(
        PublishedIngestion::from_pipeline(
            "mailbox",
            &"a".repeat(40),
            &missing
        )
        .is_err()
    );
    let [secondary, primary] = routes.as_slice() else {
        anyhow::bail!("Expected one trigger and one independent attachment")
    };
    assert!(secondary.is_secondary() && !primary.is_secondary());
    let account = source
        .get("account_id")
        .and_then(Value::as_str)
        .context("mailbox ID")?;
    let base = format!(
        "tenant/raw/email/{}/email-{account}-{}",
        "c".repeat(32),
        "d".repeat(32)
    );
    let message = format!("{base}.json");
    let attachment = format!("{base}-attachment-0");
    assert!(primary.accepts(&message, "application/json", 100));
    assert!(!secondary.accepts(&message, "application/json", 100));
    assert!(!primary.accepts(&attachment, "application/json", 100));
    for route in &routes {
        assert_eq!(route.block_id, "message");
        assert_eq!(
            route.source_capability_id.as_deref(),
            Some("utils.input.email")
        );
        assert_eq!(route.source_capability_version.as_deref(), Some("1.1.0"));
        assert_eq!(route.contract.symbol_key, "communication.mail::Message");
    }
    assert!(secondary.accepts(&attachment, "application/pdf", 1024));
    assert!(secondary.accepts(
        &format!("{base}-attachment-31"),
        "text/plain",
        10
    ));
    assert!(!secondary.accepts(
        &format!("{base}-attachment-32"),
        "text/plain",
        10
    ));
    assert!(!secondary.accepts(&attachment, "application/octet-stream", 1024));
    assert!(!secondary.accepts(
        &attachment,
        "application/pdf",
        12 * 1024 * 1024 + 1
    ));
    for foreign in [
        attachment.replace(account, &"f".repeat(32)),
        attachment.replace("/email/", "/other/"),
    ] {
        assert!(!secondary.accepts(&foreign, "text/plain", 100));
    }
    Ok(())
}
