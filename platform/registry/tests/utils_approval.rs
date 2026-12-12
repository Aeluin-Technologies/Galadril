//! Validate the release approval produced by the Utils packaging command.

use std::path::PathBuf;
use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_registry::capabilities::ExecutableCapabilityCatalog;
use galadril_registry::domain::Registry;
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::executable_capability_release::Binding;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use galadril_registry::proto::{
    ExecutableCapabilityState, SetExecutableCapabilityActivationRequest,
};
use serde_json::{Value, json};
use tonic::Request;

#[path = "support/memory.rs"]
mod memory;

#[tokio::test]
async fn packaged_utils_approval_activates_the_source_and_frontend()
-> Result<()> {
    let fixtures = PathBuf::from(std::env::var("TEST_SRCDIR")?)
        .join(std::env::var("TEST_WORKSPACE")?)
        .join("plugins/tests");
    let catalog = ExecutableCapabilityCatalog::parse(&std::fs::read(
        fixtures.join("utils-approval.json"),
    )?)?;
    let registry = Registry::new(memory::MemoryStore::default())
        .with_executable_capability_catalog(catalog);
    registry.put_tenant("tenant_a").await?;
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7; 32])?;
    let mut activate =
        Request::new(SetExecutableCapabilityActivationRequest {
            tenant_id: "tenant_a".into(),
            capability_id: "utils.input.email".into(),
            capability_version: "1.0.0".into(),
            desired_state: ExecutableCapabilityState::Active.into(),
            expected_activation_revision: None,
            actor_id: "approved-operator".into(),
            ..Default::default()
        });
    activate
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    let active = service
        .set_executable_capability_activation(activate)
        .await?
        .into_inner();
    assert_eq!(active.state, ExecutableCapabilityState::Active as i32);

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
    Ok(())
}
