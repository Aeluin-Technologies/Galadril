//! Source RPC authority is independent of a workload's pipeline read access.

use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_registry::domain::Registry;
use galadril_registry::gol::GolFile;
use galadril_registry::gol_service::SaveGolOntology;
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use galadril_registry::proto::{self};
use tonic::{Code, Request};

#[path = "support/memory.rs"]
mod memory;

#[tokio::test]
async fn a_loopback_workload_cannot_read_source_without_the_gateway_credential()
-> Result<()> {
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: "tenant_a",
            ontology_id: "workspace.private",
            display_name: "Private",
            files: vec![GolFile {
                path: "private.gol".into(),
                text: "ontology workspace.private version \"1.0.0\" {}".into(),
            }],
            author: "alice",
            expected_revision: None,
            origin: None,
        })
        .await?;
    let request = || {
        Request::new(proto::GetGolWorkspaceRequest {
            tenant_id: "tenant_a".into(),
            ontology_id: "workspace.private".into(),
            source_revision: None,
        })
    };
    let disabled = RegistryGrpc::new(registry.clone());
    assert_eq!(
        disabled
            .get_gol_workspace(request())
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let enabled = RegistryGrpc::new(registry).with_gateway_key(&[7u8; 32])?;
    assert_eq!(
        enabled
            .get_gol_workspace(request())
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let mut wrong = request();
    wrong
        .metadata_mut()
        .insert("x-galadril-registry-key", "00".repeat(32).parse()?);
    assert_eq!(
        enabled
            .get_gol_workspace(wrong)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let mut duplicate = request();
    duplicate
        .metadata_mut()
        .append("x-galadril-registry-key", "07".repeat(32).parse()?);
    duplicate
        .metadata_mut()
        .append("x-galadril-registry-key", "07".repeat(32).parse()?);
    assert_eq!(
        enabled
            .get_gol_workspace(duplicate)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let mut admitted = request();
    admitted
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    assert_eq!(
        enabled
            .get_gol_workspace(admitted)
            .await?
            .into_inner()
            .files
            .len(),
        1
    );
    Ok(())
}

#[tokio::test]
async fn dependency_preview_does_not_open_an_unapproved_import() -> Result<()>
{
    let registry = Registry::new(memory::MemoryStore::default());
    let source=registry.save_gol_ontology(SaveGolOntology {tenant_id:"tenant_a",ontology_id:"workspace.public",display_name:"Public",files:vec![GolFile {path:"public.gol".into(),text:"ontology workspace.public version \"1.0.0\" { import workspace.secret version \"1.0.0\"; entity Public { field value: workspace.secret.Hidden; } }".into()}],author:"alice",expected_revision:None,origin:None}).await?;
    let preview = registry
        .preview_gol_dependencies(
            "tenant_a",
            "workspace.public",
            &source.summary.source_revision,
            &[],
        )
        .await?;
    assert_eq!(preview.required_owners, vec!["workspace.secret"]);
    assert!(preview.plan_pin.is_none());
    assert!(preview.dependencies.is_empty());
    Ok(())
}

fn gateway_request<T>(message: T) -> Result<Request<T>> {
    let mut request = Request::new(message);
    request
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    Ok(request)
}

#[tokio::test]
async fn executable_activation_requires_gateway_and_is_tenant_version_fenced()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;

    const ID: &str = "test.algorithm.reduce";
    let config = serde_json::json!({
        "capabilities": [{
            "capability_id": ID,
            "capability_version": "1.0.0+build",
            "capability_binding": {
                "artifact_sha256": "a".repeat(64), "projection_version": 1,
                "input_path": "data", "output_key": "summary"
            }
        }],
        "legacy_capabilities": [{"capability_id": "test.algorithm.zlegacy"}]
    });
    for (size, accepted) in [(128, true), (129, false)] {
        let wire = serde_json::json!({"capabilities": [], "legacy_capabilities": [{
            "capability_id": format!("f.{}", "a".repeat(size - 2)),
            "capability_version": "1.0.0+build",
        }]});
        assert_eq!(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&wire)?)
                .is_ok(),
            accepted
        );
    }
    let registry = Registry::new(memory::MemoryStore::default())
        .with_executable_capability_catalog(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&config)?)?,
        );
    registry.put_tenant("tenant_a").await?;
    registry.put_tenant("tenant_b").await?;
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7u8; 32])?;

    let selection = |tenant: &str, id: &str, version: Option<&str>| {
        proto::ResolveExecutableCapabilityRequest {
            tenant_id: tenant.into(),
            capability_id: id.into(),
            capability_version: version.map(str::to_owned),
        }
    };
    let mutation = |desired: State, expected| {
        proto::SetExecutableCapabilityActivationRequest {
            tenant_id: "tenant_a".into(),
            capability_id: ID.into(),
            capability_version: "1.0.0+build".into(),
            desired_state: desired.into(),
            expected_activation_revision: expected,
            actor_id: "authorized-user".into(),
        }
    };
    assert_eq!(
        service
            .set_executable_capability_activation(Request::new(mutation(
                State::Active,
                None
            )),)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    assert_eq!(
        service
            .resolve_executable_capability(Request::new(selection(
                "tenant_a",
                ID,
                Some("1.0.0+build")
            )),)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let permitted = service
        .set_executable_capability_activation(gateway_request(mutation(
            State::Active,
            None,
        ))?)
        .await?
        .into_inner();
    assert_eq!(permitted.state, State::Active as i32);
    assert!(permitted.release.is_some());
    let repeated = service
        .set_executable_capability_activation(gateway_request(mutation(
            State::Active,
            permitted.activation_revision.clone(),
        ))?)
        .await?
        .into_inner();
    assert_eq!(repeated, permitted);
    let other = service
        .resolve_executable_capability(gateway_request(selection(
            "tenant_b",
            ID,
            Some("1.0.0+build"),
        ))?)
        .await?
        .into_inner();
    assert_eq!(other.state, State::Inactive as i32);
    assert!(other.release.is_none());
    for (id, version, expected) in [
        (ID, None, State::Unapproved),
        (ID, Some("9.0.0"), State::Unapproved),
        ("test.algorithm.unknown", None, State::Unapproved),
        ("test.algorithm.zlegacy", None, State::Unmanaged),
        (
            "test.algorithm.zlegacy",
            Some("1.0.0+build"),
            State::Unapproved,
        ),
    ] {
        let decision = service
            .resolve_executable_capability(gateway_request(selection(
                "tenant_a", id, version,
            ))?)
            .await?
            .into_inner();
        assert_eq!(decision.state, expected as i32);
        assert!(decision.release.is_none());
    }
    assert_eq!(
        service
            .set_executable_capability_activation(gateway_request(mutation(
                State::Revoked,
                None
            ))?)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::Aborted),
    );
    let revoked = service
        .set_executable_capability_activation(gateway_request(mutation(
            State::Revoked,
            permitted.activation_revision.clone(),
        ))?)
        .await?
        .into_inner();
    assert_ne!(revoked.activation_revision, permitted.activation_revision);
    assert_eq!(revoked.state, State::Revoked as i32);
    assert!(revoked.release.is_none());

    let list = |page_token| proto::ListExecutableCapabilitiesRequest {
        tenant_id: "tenant_a".into(),
        limit: 1,
        page_token,
    };
    assert_eq!(
        service
            .list_executable_capabilities(Request::new(list(None)))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let first = service
        .list_executable_capabilities(gateway_request(list(None))?)
        .await?
        .into_inner();
    assert!(first.next_page_token.is_some());
    assert_eq!(first.capabilities, vec![revoked.clone()]);
    let second = service
        .list_executable_capabilities(gateway_request(list(
            first.next_page_token,
        ))?)
        .await?
        .into_inner();
    assert!(second.next_page_token.is_none());
    assert_eq!(
        second.capabilities.first().map(|entry| entry.state),
        Some(State::Unmanaged as i32)
    );
    let reactivated = service
        .set_executable_capability_activation(gateway_request(mutation(
            State::Active,
            revoked.activation_revision.clone(),
        ))?)
        .await?
        .into_inner();
    assert_eq!(reactivated.state, State::Active as i32);
    assert_eq!(reactivated.release, permitted.release);
    assert_ne!(
        reactivated.activation_revision,
        permitted.activation_revision
    );
    assert_ne!(reactivated.activation_revision, revoked.activation_revision);
    Ok(())
}

#[tokio::test]
async fn registered_mcp_release_exposes_only_active_operator_tool_contract()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;

    const ID: &str = "fixture.mcp.signal";
    let config = serde_json::json!({"capabilities": [{
        "capability_id": ID, "capability_version": "1.0.0",
        "mcp_binding": {
            "artifact_sha256": "a".repeat(64), "workload_alias": "fixture-mcp",
            "audience": "https://mcp.example/fixture/mcp",
            "scopes": ["signals:read"],
            "tools": [{
                "name": "count_signals", "description": "Count admitted signal observations.",
                "input_schema": {"type":"object","additionalProperties":false}
            }]
        }
    }]});
    let catalog =
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&config)?)?;
    let registry = Registry::new(memory::MemoryStore::default())
        .with_executable_capability_catalog(catalog);
    registry.put_tenant("tenant_a").await?;
    registry.put_tenant("tenant_b").await?;
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7u8; 32])?;
    let selection = |tenant: &str| proto::ResolveExecutableCapabilityRequest {
        tenant_id: tenant.into(),
        capability_id: ID.into(),
        capability_version: Some("1.0.0".into()),
    };

    let before = service
        .resolve_executable_capability(gateway_request(selection("tenant_a"))?)
        .await?
        .into_inner();
    assert_eq!(before.state, State::Inactive as i32);
    assert!(before.release.is_none());
    let activated = service
        .set_executable_capability_activation(gateway_request(
            proto::SetExecutableCapabilityActivationRequest {
                tenant_id: "tenant_a".into(),
                capability_id: ID.into(),
                capability_version: "1.0.0".into(),
                desired_state: State::Active.into(),
                expected_activation_revision: None,
                actor_id: "authorized-user".into(),
            },
        )?)
        .await?
        .into_inner();
    let other = service
        .resolve_executable_capability(gateway_request(selection("tenant_b"))?)
        .await?
        .into_inner();
    assert_eq!(other.state, State::Inactive as i32);
    assert!(other.release.is_none());
    assert_eq!(activated.state, State::Active as i32);
    assert!(activated.activation_revision.is_some());
    let release = activated
        .release
        .ok_or_else(|| anyhow::anyhow!("MCP approval unavailable"))?;
    assert_eq!(release.capability_id, ID);
    let Some(proto::executable_capability_release::Binding::McpTool(tool)) =
        release.binding
    else {
        anyhow::bail!("Missing approved MCP tool contract");
    };
    assert_eq!(tool.workload_alias, "fixture-mcp");
    assert_eq!(tool.required_scopes, ["signals:read"]);
    let [contract] = tool.tools.as_slice() else {
        anyhow::bail!("Missing exact approved tool schema");
    };
    assert_eq!(contract.name, "count_signals");
    assert_eq!(
        serde_json::from_slice::<serde_json::Value>(
            &contract.input_schema_json
        )?,
        serde_json::json!({"type":"object","additionalProperties":false})
    );
    Ok(())
}

#[tokio::test]
async fn registered_resource_resolver_keeps_its_exact_private_projection()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;

    const ID: &str = "fixture.resource.signals";
    let config = serde_json::json!({"capabilities": [{
        "capability_id": ID, "capability_version": "1.1.0",
        "resource_resolver_binding": {
            "artifact_sha256": "c".repeat(64), "workload_alias": "fixture-resolver",
            "transfer_symbol": "signals.search::Query", "projection_version": 1
        }
    }]});
    for (field, invalid) in [
        (
            "workload_alias",
            serde_json::json!("https://unapproved.invalid"),
        ),
        ("transfer_symbol", serde_json::json!("unknown://owner")),
        ("projection_version", serde_json::json!(2)),
    ] {
        let mut tampered = config.clone();
        tampered
            .pointer_mut("/capabilities/0/resource_resolver_binding")
            .and_then(serde_json::Value::as_object_mut)
            .context("Fixture resource binding missing")?
            .insert(field.into(), invalid);
        assert!(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
                &tampered
            )?)
            .is_err()
        );
    }
    let catalog =
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&config)?)?;
    let registry = Registry::new(memory::MemoryStore::default())
        .with_executable_capability_catalog(catalog);
    registry.put_tenant("tenant_a").await?;
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7u8; 32])?;

    let candidate = service
        .resolve_executable_capability(gateway_request(
            proto::ResolveExecutableCapabilityRequest {
                tenant_id: "tenant_a".into(),
                capability_id: ID.into(),
                capability_version: Some("1.1.0".into()),
            },
        )?)
        .await?
        .into_inner();
    assert_eq!(candidate.state, State::Inactive as i32);
    assert_eq!(
        candidate.kind,
        proto::ExecutableCapabilityKind::ResourceResolver as i32
    );
    assert!(candidate.release.is_none());
    let activated = service
        .set_executable_capability_activation(gateway_request(
            proto::SetExecutableCapabilityActivationRequest {
                tenant_id: "tenant_a".into(),
                capability_id: ID.into(),
                capability_version: "1.1.0".into(),
                desired_state: State::Active.into(),
                expected_activation_revision: None,
                actor_id: "authorized-user".into(),
            },
        )?)
        .await?
        .into_inner();
    assert_eq!(activated.state, State::Active as i32);
    let binding = activated
        .release
        .as_ref()
        .and_then(|release| release.binding.as_ref());
    let Some(proto::executable_capability_release::Binding::ResourceResolver(
        binding,
    )) = binding
    else {
        anyhow::bail!("Approved resource resolver binding unavailable");
    };
    assert_eq!(binding.projection_version, 1);
    assert_eq!(binding.workload_alias, "fixture-resolver");
    assert_eq!(binding.transfer_symbol, "signals.search::Query");
    assert_eq!(binding.artifact_sha256, "c".repeat(64));
    let list = proto::ListExecutableCapabilitiesRequest {
        tenant_id: "tenant_a".into(),
        limit: 1,
        page_token: None,
    };
    assert_eq!(
        service
            .list_executable_capabilities(Request::new(list.clone()))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let page = service
        .list_executable_capabilities(gateway_request(list)?)
        .await?
        .into_inner();
    assert_eq!(page.capabilities, vec![activated]);
    Ok(())
}
