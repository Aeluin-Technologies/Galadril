//! Source RPC authority is independent of a workload's pipeline read access.

use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_registry::domain::Registry;
use galadril_registry::gol::GolFile;
use galadril_registry::gol_service::SaveGolOntology;
use galadril_registry::grpc::RegistryGrpc;
use galadril_registry::proto::registry_server::Registry as RegistryRpc;
use galadril_registry::proto::{self};
use galadril_registry::storage::RevisionStore;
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
    let disabled = RegistryGrpc::new(Arc::clone(&registry));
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

fn archive_fixture(
    entries: &[(&str, &str)],
    deflated: bool,
) -> Result<Vec<u8>> {
    use std::io::{Cursor, Write};

    use zip::write::SimpleFileOptions;

    let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
    let method = if deflated {
        zip::CompressionMethod::Deflated
    } else {
        zip::CompressionMethod::Stored
    };
    for (name, body) in entries {
        writer.start_file(
            *name,
            SimpleFileOptions::default().compression_method(method),
        )?;
        writer.write_all(body.as_bytes())?;
    }
    Ok(writer.finish()?.into_inner())
}

#[tokio::test]
async fn imported_archive_is_tenant_scoped_idempotent_and_inert() -> Result<()>
{
    use proto::ExecutableCapabilityState as State;
    use sha2::{Digest, Sha256};

    let store = memory::MemoryStore::default();
    let service = RegistryGrpc::new(Arc::new(Registry::new(store.clone())))
        .with_gateway_key(&[7; 32])?;
    let manifest = r#"{
        "schema_version":1,"id":"review_fixture","version":"1.0.0",
        "model_requirements":[{"slot":"analysis.summary","capability":"generation"}],
        "capabilities":[{
            "id":"review_fixture.algorithm.count","plugin_id":"review_fixture",
            "plugin_version":"1.0.0","kind":"algorithm","targets":["pipeline"],
            "name":"Count","description":"Count records.","step_type":"algorithm",
            "parameters_schema":{"type":"object"}
        }],
        "ontologies":[{"id":"review_fixture.example","name":"Review data","version":"1.0.0","files":["example.gol"]}],
        "bindings":{"review_fixture.algorithm.count":{"pipeline":"galadril_plugins.review_fixture.factories.Count"}},
        "frontend":{"review_fixture.algorithm.count":{
            "version":1,"permission":"view","actions":[],
            "entries":[{"id":"inspect","kind":"page","title":"Review","route":"/extensions/review_fixture"}]
        }}
    }"#;
    let payload = archive_fixture(
        &[
            ("plugin.json", manifest),
            (
                "example.gol",
                r#"ontology review_fixture.example version "1.0.0" { entity Test { field name: String; } }"#,
            ),
        ],
        true,
    )?;
    let request = |tenant: &str| proto::ImportPluginArchiveRequest {
        tenant_id: tenant.into(),
        actor_id: "approved-reviewer".into(),
        archive: payload.clone(),
    };
    assert_eq!(
        service
            .import_plugin_archive(Request::new(request("tenant_a")))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    assert!(!store.tenant_exists("tenant_a").await?);
    let receipt = service
        .import_plugin_archive(gateway_request(request("tenant_a"))?)
        .await?
        .into_inner();
    assert_eq!(receipt.plugin_id, "review_fixture");
    assert_eq!(receipt.version, "1.0.0");
    assert_eq!(receipt.sha256, format!("{:x}", Sha256::digest(&payload)));
    assert_eq!(receipt.files, ["example.gol", "plugin.json"]);
    let before = store.load("tenant_a", None).await?;
    let repeated = service
        .import_plugin_archive(gateway_request(request("tenant_a"))?)
        .await?
        .into_inner();
    assert_eq!(receipt, repeated);
    assert_eq!(
        before.revision_id,
        store.load("tenant_a", None).await?.revision_id
    );
    assert!(!store.tenant_exists("tenant_b").await?);

    let catalog = service
        .list_executable_capabilities(gateway_request(
            proto::ListExecutableCapabilitiesRequest {
                tenant_id: "tenant_a".into(),
                limit: 10,
                page_token: None,
            },
        )?)
        .await?
        .into_inner();
    assert!(catalog.capabilities.is_empty());
    assert_eq!(catalog.pending_archives.len(), 1);
    let pending = catalog
        .pending_archives
        .first()
        .context("missing submission")?;
    assert_eq!(pending.sha256, receipt.sha256);
    assert_eq!(pending.plugin_id, receipt.plugin_id);
    assert_eq!(pending.version, receipt.version);
    assert!(pending.files.is_empty());
    let activate = proto::SetExecutableCapabilityActivationRequest {
        tenant_id: "tenant_a".into(),
        capability_id: "review_fixture.algorithm.count".into(),
        capability_version: "1.0.0".into(),
        desired_state: State::Active.into(),
        actor_id: "approved-reviewer".into(),
        expected_activation_revision: None,
        ..Default::default()
    };
    assert!(
        service
            .set_executable_capability_activation(gateway_request(activate)?)
            .await
            .is_err()
    );
    verify_archive_distribution(store, &receipt.sha256, &payload).await?;
    let stored = serde_json::to_value(before.state)?;
    let pointer =
        format!("/plugin_archives/{}/receipt/sha256", receipt.sha256);
    assert_eq!(
        stored.pointer(&pointer),
        Some(&serde_json::json!(receipt.sha256))
    );
    Ok(())
}

async fn verify_archive_distribution(
    store: memory::MemoryStore,
    digest: &str,
    bytes: &[u8],
) -> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;
    use serde_json::json;
    let id = "review_fixture.algorithm.count";
    let binding = json!({
        "artifact_sha256": "b".repeat(64),
        "projection_version": 1,
        "input_path": "data",
        "output_key": "count"
    });
    let private = json!({
        "capability_id": id,
        "capability_version": "1.0.0",
        "capability_binding": binding,
        "tenant_archive": {"tenant_id": "tenant_a", "sha256": digest},
        "marketplace": {
            "name": "Private count",
            "description": "Private listing",
            "publisher": "Tenant",
            "origin": "community"
        }
    });
    let public = json!({
        "capability_id": "sample.algorithm.global",
        "capability_version": "1.0.0",
        "capability_binding": binding,
        "marketplace": {
            "name": "Shared count",
            "description": "Official listing",
            "publisher": "Platform",
            "origin": "official"
        }
    });
    let catalog = |local: &serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
            &json!({"capabilities":[local,public]}),
        )?)
    };
    let mut unscoped = private.clone();
    unscoped
        .as_object_mut()
        .context("missing approval")?
        .remove("tenant_archive");
    assert!(catalog(&unscoped).is_err());
    let mut impersonation = private.clone();
    *impersonation
        .pointer_mut("/marketplace/origin")
        .context("missing origin")? = json!("official");
    assert!(catalog(&impersonation).is_err());
    let mut shadow = private.clone();
    *shadow.pointer_mut("/capability_id").context("missing ID")? =
        json!("sample.algorithm.global");
    assert!(catalog(&shadow).is_err());
    for (field, value) in [
        ("/tenant_archive/sha256", json!("c".repeat(64))),
        ("/capability_version", json!("1.0.1")),
        ("/capability_id", json!("review_fixture.algorithm.extra")),
    ] {
        let mut substituted = private.clone();
        *substituted.pointer_mut(field).context("missing pin")? = value;
        let changed = RegistryGrpc::new(Arc::new(
            Registry::new(store.clone())
                .with_executable_capability_catalog(catalog(&substituted)?),
        ))
        .with_gateway_key(&[7; 32])?;
        let visible = changed
            .list_executable_capabilities(gateway_request(
                proto::ListExecutableCapabilitiesRequest {
                    tenant_id: "tenant_a".into(),
                    limit: 1,
                    page_token: None,
                },
            )?)
            .await?
            .into_inner();
        assert!(visible.next_page_token.is_none());
        assert_eq!(
            visible
                .capabilities
                .first()
                .map(|row| row.capability_id.as_str()),
            Some("sample.algorithm.global")
        );
    }
    let service = RegistryGrpc::new(Arc::new(
        Registry::new(store.clone())
            .with_executable_capability_catalog(catalog(&private)?),
    ))
    .with_gateway_key(&[7; 32])?;
    // Even possession and re-submission of identical bytes cannot transfer
    // approval.
    service
        .import_plugin_archive(gateway_request(
            proto::ImportPluginArchiveRequest {
                tenant_id: "tenant_b".into(),
                actor_id: "reviewer".into(),
                archive: bytes.to_vec(),
            },
        )?)
        .await?;
    for (tenant, owner) in
        [("tenant_b", false), ("tenant_c", false), ("tenant_a", true)]
    {
        let page = service
            .list_executable_capabilities(gateway_request(
                proto::ListExecutableCapabilitiesRequest {
                    tenant_id: tenant.into(),
                    limit: 10,
                    page_token: None,
                },
            )?)
            .await?
            .into_inner();
        assert_eq!(
            page.pending_archives.len(),
            usize::from(tenant == "tenant_b")
        );
        let releases = page.capabilities;
        assert_eq!(releases.len(), if owner { 2 } else { 1 });
        assert!(
            releases
                .iter()
                .any(|r| r.capability_id == "sample.algorithm.global" &&
                    r.state == State::Inactive as i32)
        );
        let decision = service
            .resolve_executable_capability(gateway_request(
                proto::ResolveExecutableCapabilityRequest {
                    tenant_id: tenant.into(),
                    capability_id: id.into(),
                    capability_version: Some("1.0.0".into()),
                },
            )?)
            .await?
            .into_inner();
        assert_eq!(decision.marketplace_json.is_some(), owner);
        assert_eq!(decision.release_sha256.is_some(), owner);
        let activation = service
            .set_executable_capability_activation(gateway_request(
                proto::SetExecutableCapabilityActivationRequest {
                    tenant_id: tenant.into(),
                    capability_id: id.into(),
                    capability_version: "1.0.0".into(),
                    actor_id: "manager".into(),
                    desired_state: State::Active.into(),
                    expected_release_sha256: decision.release_sha256,
                    ..Default::default()
                },
            )?)
            .await;
        assert_eq!(activation.is_ok(), owner);
    }
    assert!(!store.tenant_exists("tenant_c").await?);
    Ok(())
}

#[tokio::test]
async fn archive_import_cannot_replace_or_claim_another_namespace()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use serde_json::json;
    use sha2::{Digest, Sha256};

    let zip = |plugin: &str, description: &str| -> Result<_> {
        let id = format!("{plugin}.algorithm.review");
        let handler = format!("galadril_plugins.{plugin}.factories.Review");
        let manifest = json!({
            "id": plugin,
            "version": "2.0.0",
            "capabilities": [{
                "id": id, "plugin_id": plugin, "plugin_version": "2.0.0",
                "name": "Review", "description": description,
                "kind": "algorithm", "targets": ["pipeline"],
                "step_type": "algorithm", "parameters_schema": {"type": "object"}
            }],
            "bindings": {id: {"pipeline": handler}},
        });
        archive_fixture(&[("plugin.json", &manifest.to_string())], false)
    };
    let binding = json!({
        "artifact_sha256": "b".repeat(64), "projection_version": 1,
        "input_path": "data", "output_key": "review"
    });
    let approved_archive = zip("pinned", "Original reviewed package.")?;
    let reviewed = format!("{:x}", Sha256::digest(&approved_archive));
    let global = json!({
        "capability_id": "reserved.algorithm.deployed",
        "capability_version": "1.0.0",
        "capability_binding": binding
    });
    let local = |namespace: &str, capability: &str, digest: &str| {
        json!({
            "capability_id": format!("{namespace}.algorithm.{capability}"),
            "capability_version": "2.0.0", "capability_binding": binding,
            "tenant_archive": {"tenant_id": "tenant_a", "sha256": digest},
            "marketplace": {
                "name": "Private review", "description": "Review records.",
                "publisher": "Tenant", "origin": "community"
            }
        })
    };
    let pinned = local("pinned", "review", &reviewed);
    let catalog = |private: &serde_json::Value| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
            "capabilities": [global, pinned, private],
            "legacy_capabilities": [{"capability_id": "legacy.algorithm.run"}]
        }))?)
    };
    for rejected in [
        local("reserved", "extra", &reviewed),
        local("legacy", "extra", &reviewed),
        local("pinned", "extra", &"c".repeat(64)),
    ] {
        assert!(catalog(&rejected).is_err());
    }

    let store = memory::MemoryStore::default();
    let service = RegistryGrpc::new(Arc::new(
        Registry::new(store.clone()).with_executable_capability_catalog(
            catalog(&local("pinned", "extra", &reviewed))?,
        ),
    ))
    .with_gateway_key(&[7; 32])?;
    let submit = |tenant: &str, archive: Vec<u8>| {
        gateway_request(proto::ImportPluginArchiveRequest {
            tenant_id: tenant.into(),
            actor_id: "approved-reviewer".into(),
            archive,
        })
    };
    for rejected in [
        zip("reserved", "Different ID and version from global release.")?,
        zip("legacy", "Different ID and version from legacy release.")?,
        zip("pinned", "Digest differs from the tenant approval.")?,
    ] {
        assert_eq!(
            service
                .import_plugin_archive(submit("tenant_a", rejected)?)
                .await
                .err()
                .map(|error| error.code()),
            Some(Code::InvalidArgument)
        );
        assert!(!store.tenant_exists("tenant_a").await?);
    }

    let pending = zip("pending", "A new release submitted for review.")?;
    let original = service
        .import_plugin_archive(submit("tenant_a", pending.clone())?)
        .await?
        .into_inner();
    let revision = store.load("tenant_a", None).await?.revision_id;
    assert_eq!(
        service
            .import_plugin_archive(submit(
                "tenant_a",
                zip("pending", "A different archive under the same release.")?,
            )?)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::InvalidArgument)
    );
    assert_eq!(
        service
            .import_plugin_archive(submit("tenant_a", pending.clone())?)
            .await?
            .into_inner(),
        original
    );
    assert_eq!(store.load("tenant_a", None).await?.revision_id, revision);
    assert_eq!(
        service
            .import_plugin_archive(submit("tenant_b", pending)?)
            .await?
            .into_inner(),
        original
    );
    assert_eq!(
        service
            .import_plugin_archive(submit("tenant_a", approved_archive)?)
            .await?
            .into_inner()
            .sha256,
        reviewed
    );
    Ok(())
}

#[tokio::test]
async fn malformed_or_active_plugin_archives_leave_storage_untouched()
-> Result<()> {
    use std::io::Cursor;

    use zip::write::SimpleFileOptions;

    let store = memory::MemoryStore::default();
    let service = RegistryGrpc::new(Arc::new(Registry::new(store.clone())))
        .with_gateway_key(&[7; 32])?;
    let manifest = r#"{"id":"review-fixture","version":"1.0.0","capabilities":[],"bindings":{}}"#;
    let valid = archive_fixture(&[("plugin.json", manifest)], false)?;
    let mut trailing = valid.clone();
    trailing.push(0);
    let mut symlink = zip::ZipWriter::new(Cursor::new(Vec::new()));
    symlink.add_symlink(
        "plugin.json",
        "other.json",
        SimpleFileOptions::default(),
    )?;
    let symlink = symlink.finish()?.into_inner();
    let mut duplicate = archive_fixture(
        &[
            ("plugin.json", manifest),
            ("one.json", "{}"),
            ("two.json", "{}"),
        ],
        false,
    )?;
    let offsets: Vec<_> = duplicate
        .windows(8)
        .enumerate()
        .filter_map(|(index, window)| (window == b"two.json").then_some(index))
        .collect();
    for offset in offsets {
        duplicate
            .get_mut(offset..offset + 8)
            .context("Broken duplicate ZIP fixture")?
            .copy_from_slice(b"one.json");
    }
    let overexpanded = format!("{{\"value\":\"{}\"}}", "a".repeat(128 * 1024));
    for archive in [
        Vec::new(),
        trailing,
        symlink,
        duplicate,
        archive_fixture(
            &[(
                "plugin.json",
                r#"{"id":"review-fixture","version":"1.0.0","capabilities":[],"bindings":{},"model_requirements":[{"slot":"summary","capability":"generation"},{"slot":"summary","capability":"ocr"}]}"#,
            )],
            false,
        )?,
        archive_fixture(
            &[(
                "plugin.json",
                r#"{"id":"review-fixture","version":"1.0.0","capabilities":[],"bindings":{},"model_requirements":[{"slot":"summary","capability":"generation","endpoint":"https://example.org"}]}"#,
            )],
            false,
        )?,
        archive_fixture(
            &[("plugin.json", manifest), ("../escape.json", "{}")],
            false,
        )?,
        archive_fixture(
            &[
                ("plugin.json", manifest),
                ("payload.js", "export default 0"),
            ],
            false,
        )?,
        archive_fixture(
            &[
                ("plugin.json", manifest),
                ("sample.json", r#"{"html":"<script>test</script>"}"#),
            ],
            false,
        )?,
        archive_fixture(
            &[("plugin.json", manifest), ("huge.json", &overexpanded)],
            true,
        )?,
        archive_fixture(
            &[(
                "plugin.json",
                r#"{"id":"core","version":"1","capabilities":[],"bindings":{}}"#,
            )],
            false,
        )?,
    ] {
        let result = service
            .import_plugin_archive(gateway_request(
                proto::ImportPluginArchiveRequest {
                    tenant_id: "tenant_a".into(),
                    actor_id: "approved-reviewer".into(),
                    archive,
                },
            )?)
            .await;
        assert_eq!(
            result.err().map(|error| error.code()),
            Some(Code::InvalidArgument)
        );
        assert!(!store.tenant_exists("tenant_a").await?);
    }
    Ok(())
}

#[tokio::test]
async fn executable_activation_requires_gateway_and_is_tenant_version_fenced()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;

    const ID: &str = "test.algorithm.reduce";
    let frontend = serde_json::json!({
        "version": 1,
        "entries": [{
            "id": "configuration", "kind": "settings",
            "title": "Configure", "action": "update",
            "fields": [{"id": "output", "type": "text", "label": "Output", "required": false}]
        }],
        "actions": ["update"],
        "permission": "manage"
    });
    let marketplace = serde_json::json!({
        "name": "Reduce",
        "description": "Summarize records.",
        "publisher": "Fixture Publisher",
        "origin": "official",
        "configurationRequired": true
    });
    let config = serde_json::json!({
        "capabilities": [{
            "capability_id": ID,
            "capability_version": "1.0.0+build",
            "capability_binding": {
                "artifact_sha256": "a".repeat(64), "projection_version": 1,
                "input_path": "data", "output_key": "summary"
            },
            "frontend": &frontend,
            "marketplace": &marketplace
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
    let store = memory::MemoryStore::default();
    let registry = Registry::new(store.clone())
        .with_executable_capability_catalog(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&config)?)?,
        );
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
            ..Default::default()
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
    let cold = service
        .list_executable_capabilities(gateway_request(
            proto::ListExecutableCapabilitiesRequest {
                tenant_id: "tenant_a".into(),
                limit: 1,
                page_token: None,
            },
        )?)
        .await?
        .into_inner();
    let [candidate] = cold.capabilities.as_slice() else {
        anyhow::bail!("Expected first approved candidate");
    };
    assert_eq!(candidate.capability_id, ID);
    assert_eq!(candidate.state, State::Inactive as i32);
    assert!(candidate.release.is_none());
    assert_eq!(
        serde_json::from_str::<serde_json::Value>(
            candidate
                .marketplace_json
                .as_deref()
                .context("Missing marketplace listing")?,
        )?,
        marketplace
    );
    assert!(!store.tenant_exists("tenant_a").await?);
    for rejected in [
        proto::SetExecutableCapabilityActivationRequest {
            capability_version: "9.0.0".into(),
            ..mutation(State::Active, None)
        },
        mutation(State::Revoked, None),
        mutation(
            State::Active,
            Some("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".into()),
        ),
    ] {
        assert!(
            service
                .set_executable_capability_activation(gateway_request(
                    rejected
                )?)
                .await
                .is_err()
        );
        assert!(!store.tenant_exists("tenant_a").await?);
    }
    let permitted = service
        .set_executable_capability_activation(gateway_request(mutation(
            State::Active,
            None,
        ))?)
        .await?
        .into_inner();
    assert_eq!(permitted.state, State::Active as i32);
    assert!(store.tenant_exists("tenant_a").await?);
    let frontend_json = permitted
        .release
        .as_ref()
        .and_then(|release| release.frontend_json.as_deref())
        .context("Missing approved frontend descriptor")?;
    assert_eq!(
        serde_json::from_str::<serde_json::Value>(frontend_json)?,
        frontend
    );
    assert_eq!(permitted.marketplace_json, candidate.marketplace_json);
    for (pointer, replacement) in [
        (
            "/capabilities/0/frontend/permission",
            serde_json::json!("view"),
        ),
        (
            "/capabilities/0/marketplace/publisher",
            serde_json::json!("Another Publisher"),
        ),
    ] {
        let mut substituted = config.clone();
        *substituted
            .pointer_mut(pointer)
            .context("Missing approved frontend field")? = replacement;
        let changed = Registry::new(store.clone())
            .with_executable_capability_catalog(
                ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
                    &substituted,
                )?)?,
            );
        let changed =
            RegistryGrpc::new(Arc::new(changed)).with_gateway_key(&[7; 32])?;
        let decision = changed
            .resolve_executable_capability(gateway_request(selection(
                "tenant_a",
                ID,
                Some("1.0.0+build"),
            ))?)
            .await?
            .into_inner();
        assert_eq!(decision.state, State::Unapproved as i32);
        assert!(decision.release.is_none());
        assert!(
            changed
                .set_executable_capability_activation(gateway_request(
                    mutation(
                        State::Active,
                        permitted.activation_revision.clone()
                    )
                )?)
                .await
                .is_err()
        );
    }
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
    assert!(!store.tenant_exists("tenant_b").await?);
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
    assert_eq!(revoked.marketplace_json, permitted.marketplace_json);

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

#[test]
fn frontend_approval_rejects_invalid_descriptors() -> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use serde_json::json;

    let parse = |entry| {
        ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&json!({
            "capabilities": [{
                "capability_id": "test.algorithm.reduce",
                "capability_version": "1.0.0",
                "capability_binding": {
                    "artifact_sha256": "a".repeat(64), "projection_version": 1,
                    "input_path": "data", "output_key": "summary"
                },
                "frontend": entry
            }]
        }))?)
    };
    let approved = json!({
        "version": 1,
        "entries": [{
            "id": "configuration", "kind": "page", "title": "Configure",
            "route": "/extensions/configuration/:resource",
            "aliases": ["/extensions/legacy/:resource"],
            "action": "update",
            "description": "Set the output.",
            "fields": [{"id": "output", "type": "text", "label": "Output"}]
        }],
        "actions": ["update"],
        "permission": "manage"
    });
    parse(approved.clone())?;
    for (pointer, value) in [
        ("/version", json!(2)),
        ("/entries/0/id", json!("../settings")),
        ("/entries/0/route", json!("//external.invalid")),
        (
            "/entries/0/route",
            json!("/extensions/a/:parameter/:parameter"),
        ),
        ("/entries/0/route", json!("/settings/account")),
        (
            "/entries/0/aliases",
            json!(["/extensions/configuration/:other"]),
        ),
        ("/entries/0/action", json!("undeclared")),
        ("/entries/0/kind", json!("unknown")),
        ("/entries/0/title", json!("")),
        ("/entries/0/title", json!("<script>setup</script>")),
        ("/entries/0/fields/0/id", json!("operation")),
        ("/entries/0/fields", json!(["f".repeat(65536)])),
        ("/actions", json!(["update", "update"])),
        ("/permission", json!("administrator")),
        ("/entries/0/description", json!("b".repeat(32768))),
    ] {
        let mut invalid = approved.clone();
        *invalid.pointer_mut(pointer).with_context(|| {
            format!("Missing test descriptor field {pointer}")
        })? = value;
        assert!(parse(invalid).is_err(), "{pointer}");
    }
    for (pointer, key, value) in [
        ("", "artifact_sha256", json!("b".repeat(64))),
        ("/entries/0", "renderer", json!("trusted_module")),
        ("/entries/0", "renderer", json!("declarative")),
        ("/entries/0", "script", json!("example()")),
        ("/entries/0", "html", json!("<input>")),
        ("/entries/0", "css", json!("display:none")),
        ("/entries/0", "template", json!("<div></div>")),
        ("/entries/0/fields/0", "onclick", json!("example()")),
    ] {
        let mut executable = approved.clone();
        executable
            .pointer_mut(pointer)
            .and_then(serde_json::Value::as_object_mut)
            .context("Missing test metadata container")?
            .insert(key.into(), value);
        assert!(parse(executable).is_err(), "{pointer}/{key}");
    }
    Ok(())
}

#[test]
fn frontend_approval_requires_bounded_explicit_credential_flow() -> Result<()>
{
    use galadril_registry::domain::frontend::FrontendDescriptor;
    use serde_json::json;

    let panel = json!({
        "version": 1,
        "permission": "view",
        "actions": ["accounts", "rotate"],
        "entries": [
            {
                "id": "credentials",
                "kind": "page",
                "title": "Credential settings",
                "route": "/extensions/fixture",
                "layout": "table",
                "loadAction": "accounts",
                "target": "rotate",
                "results": [
                    {"id": "connection", "label": "Connection"},
                    {"id": "may_rotate", "label": "May rotate", "hidden": true}
                ]
            },
            {
                "id": "rotate",
                "kind": "modal",
                "title": "Rotate credential",
                "when": {"field":"may_rotate", "equals":true},
                "fields": [
                    {"id":"connection","type":"text","label":"Connection","context":true},
                    {"id":"secret","type":"password","label":"New secret","required":true,"step":"confirm"}
                ],
                "steps":[{"id":"confirm","title":"Confirm","action":"rotate"}]
            }
        ]
    });
    let parse = |value: &serde_json::Value| {
        FrontendDescriptor::parse(&serde_json::to_string(value)?)
    };
    let descriptor = parse(&panel)?;
    assert_eq!(descriptor.read_actions().collect::<Vec<_>>(), ["accounts"]);
    assert!(descriptor.permits_action("rotate"));
    for (pointer, key, value) in [
        ("/entries/0", "children", json!(["rotate"])),
        ("/entries/1", "target", json!("credentials")),
        (
            "/entries/1",
            "when",
            json!({"field":"not_projected","equals":true}),
        ),
        ("/entries/1/fields/0", "default", json!("private")),
        ("/entries/1/fields/1", "default", json!("private")),
        ("/entries/1/fields/1", "context", json!(true)),
        ("/entries/1/steps/0", "action", serde_json::Value::Null),
    ] {
        let mut invalid = panel.clone();
        invalid
            .pointer_mut(pointer)
            .and_then(serde_json::Value::as_object_mut)
            .context("Missing test metadata container")?
            .insert(key.into(), value);
        assert!(parse(&invalid).is_err(), "{pointer}/{key}");
    }
    Ok(())
}

#[test]
fn marketplace_approval_verifies_inline_png_and_rejects_external_artifacts()
-> Result<()> {
    use base64::Engine as _;
    use base64::engine::general_purpose::STANDARD;
    use galadril_registry::domain::marketplace::MarketplaceDescriptor;
    use serde_json::json;
    use sha2::{Digest, Sha256};

    let png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jEWQAAAAASUVORK5CYII=";
    let bytes = STANDARD.decode(png)?;
    let hash = format!("{:x}", Sha256::digest(&bytes));
    let descriptor = json!({
        "name": "Tenant probe",
        "description": "Count tenant records.",
        "publisher": "Fixture publisher",
        "origin": "community",
        "readme": format!("[Reference](https://reference.invalid/path)\n\n![Fixture](sha256:{hash})"),
        "illustrations": [{"sha256":hash,"alt":"A sample pixel","png":png}]
    });
    let parse = |value: &serde_json::Value| {
        MarketplaceDescriptor::parse(&serde_json::to_string(value)?)
    };
    parse(&descriptor)?;
    for (pointer, key, value) in [
        ("", "origin", json!("unsupported")),
        ("", "homepage", json!("https://example.invalid")),
        (
            "",
            "readme",
            json!("[Unexpected](javascript:window.close())"),
        ),
        ("", "readme", json!("[Unexpected](http://example.invalid)")),
        ("/illustrations/0", "sha256", json!("d".repeat(64))),
        (
            "/illustrations/0",
            "png",
            json!("data:image/png;base64,ABCD"),
        ),
    ] {
        let mut invalid = descriptor.clone();
        invalid
            .pointer_mut(pointer)
            .and_then(serde_json::Value::as_object_mut)
            .context("Missing test Marketplace container")?
            .insert(key.into(), value);
        assert!(parse(&invalid).is_err(), "{pointer}/{key}");
    }
    let mut invalid = descriptor;
    let image = invalid
        .pointer_mut("/illustrations/0")
        .and_then(serde_json::Value::as_object_mut)
        .context("Missing image")?;
    let truncated = bytes
        .get(..bytes.len().saturating_sub(12))
        .context("Invalid test PNG")?;
    image.insert(
        "sha256".into(),
        json!(format!("{:x}", Sha256::digest(truncated))),
    );
    image.insert("png".into(), json!(STANDARD.encode(truncated)));
    assert!(parse(&invalid).is_err());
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
                ..Default::default()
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
                ..Default::default()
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

#[tokio::test]
async fn installation_parameters_and_version_replacement_are_fenced()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;
    use serde_json::{Value, json};

    const DEP: &str = "fixture.algorithm.observe";
    const APP: &str = "fixture.algorithm.aggregate";
    const INTERMEDIATE: &str = "fixture.algorithm.normalize";
    let approval = |id, version, marketplace| {
        json!({
            "capability_id": id,
            "capability_version": version,
            "capability_binding": {
                "artifact_sha256": "a".repeat(64), "projection_version": 1,
                "input_path": "data", "output_key": "output"
            },
            "marketplace": marketplace
        })
    };
    let install = json!({
        "name": "Aggregate observations", "description": "Review approved observations.",
        "publisher": "Fixture", "origin": "official",
        "installation": {
            "version": 1,
            "inputs": [
                {"id":"batch","type":"integer","label":"Batch size","required":true,"min":1,"max":50},
                {"id":"mode","type":"select","label":"Mode","required":true,"options":["Daily","Hourly"]}
            ],
            "dependencies": [{"capabilityId":DEP,"version":"1.0.0"}],
            "outputs": ["Observation report"]
        }
    });
    let mut intermediate = install.clone();
    *intermediate
        .pointer_mut("/installation/dependencies")
        .context("Missing dependency fixture")? =
        json!([{"capabilityId":APP,"version":"2.0.0"}]);
    let mut exclusive_upgrade = install.clone();
    *exclusive_upgrade
        .pointer_mut("/installation/dependencies")
        .context("Missing dependency fixture")? =
        json!([{"capabilityId":INTERMEDIATE,"version":"1.0.0"}]);
    let config = json!({"capabilities":[
        approval(DEP, "1.0.0", Value::Null),
        approval(APP, "1.0.0", install.clone()),
        approval(APP, "2.0.0", install),
        approval(INTERMEDIATE, "1.0.0", intermediate),
        approval(APP, "3.0.0", exclusive_upgrade)
    ]});
    let store = memory::MemoryStore::default();
    let registry = Registry::new(store.clone())
        .with_executable_capability_catalog(
            ExecutableCapabilityCatalog::parse(&serde_json::to_vec(&config)?)?,
        );
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[7; 32])?;
    let select = |id: &str, version: &str| {
        gateway_request(proto::ResolveExecutableCapabilityRequest {
            tenant_id: "tenant_a".into(),
            capability_id: id.into(),
            capability_version: Some(version.into()),
        })
    };
    let command = |id: &str, version: &str| {
        proto::SetExecutableCapabilityActivationRequest {
            tenant_id: "tenant_a".into(),
            capability_id: id.into(),
            capability_version: version.into(),
            actor_id: "authorized-manager".into(),
            desired_state: State::Active.into(),
            ..Default::default()
        }
    };
    let available = service
        .resolve_executable_capability(select(APP, "1.0.0")?)
        .await?
        .into_inner();
    let digest = available.release_sha256.context("Missing release digest")?;
    assert!(available.installation_json.is_none());
    let first = proto::SetExecutableCapabilityActivationRequest {
        expected_release_sha256: Some(digest),
        installation_json: Some(r#"{"batch":2,"mode":"Daily"}"#.into()),
        ..command(APP, "1.0.0")
    };
    assert!(
        service
            .set_executable_capability_activation(gateway_request(
                first.clone()
            )?)
            .await
            .is_err()
    );
    assert!(!store.tenant_exists("tenant_a").await?);
    let dependency = service
        .set_executable_capability_activation(gateway_request(command(
            DEP, "1.0.0",
        ))?)
        .await?
        .into_inner();
    let before = store.load("tenant_a", None).await?.revision_id;
    for rejected in [
        proto::SetExecutableCapabilityActivationRequest {
            expected_release_sha256: None,
            ..first.clone()
        },
        proto::SetExecutableCapabilityActivationRequest {
            expected_release_sha256: Some("f".repeat(64)),
            ..first.clone()
        },
        proto::SetExecutableCapabilityActivationRequest {
            installation_json: None,
            ..first.clone()
        },
        proto::SetExecutableCapabilityActivationRequest {
            installation_json: Some(r#"{"batch":51,"mode":"Daily"}"#.into()),
            ..first.clone()
        },
        proto::SetExecutableCapabilityActivationRequest {
            installation_json: Some(
                r#"{"batch":2,"batch":3,"mode":"Daily"}"#.into(),
            ),
            ..first.clone()
        },
    ] {
        assert!(
            service
                .set_executable_capability_activation(gateway_request(
                    rejected
                )?)
                .await
                .is_err()
        );
        assert_eq!(store.load("tenant_a", None).await?.revision_id, before);
    }

    let installed = service
        .set_executable_capability_activation(gateway_request(first.clone())?)
        .await?
        .into_inner();
    assert_eq!(
        installed.installation_json.as_deref(),
        Some(r#"{"batch":2,"mode":"Daily"}"#)
    );
    let edited = service
        .set_executable_capability_activation(gateway_request(
            proto::SetExecutableCapabilityActivationRequest {
                expected_activation_revision: installed
                    .activation_revision
                    .clone(),
                installation_json: Some(
                    r#"{"batch":12,"mode":"Hourly"}"#.into(),
                ),
                ..first
            },
        )?)
        .await?
        .into_inner();
    assert_eq!(
        edited.installation_json.as_deref(),
        Some(r#"{"batch":12,"mode":"Hourly"}"#)
    );
    assert_ne!(installed.activation_revision, edited.activation_revision);
    assert_eq!(installed.installation_id, installed.activation_revision);
    assert_eq!(installed.installation_id, edited.installation_id);
    assert_eq!(edited.installation_version.as_deref(), Some("1.0.0"));

    let newer = service
        .resolve_executable_capability(select(APP, "2.0.0")?)
        .await?
        .into_inner();
    let upgrade = proto::SetExecutableCapabilityActivationRequest {
        expected_release_sha256: newer.release_sha256,
        replaces_version: Some("1.0.0".into()),
        replaces_revision: edited.activation_revision.clone(),
        installation_json: Some(r#"{"batch":7,"mode":"Daily"}"#.into()),
        ..command(APP, "2.0.0")
    };
    let stale = proto::SetExecutableCapabilityActivationRequest {
        replaces_revision: installed.activation_revision,
        ..upgrade.clone()
    };
    assert_eq!(
        service
            .set_executable_capability_activation(gateway_request(stale)?)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::Aborted)
    );
    let still_active = service
        .resolve_executable_capability(select(APP, "1.0.0")?)
        .await?
        .into_inner();
    assert_eq!(still_active, edited);
    let upgraded = service
        .set_executable_capability_activation(gateway_request(upgrade)?)
        .await?
        .into_inner();
    assert_eq!(upgraded.state, State::Active as i32);
    assert_eq!(upgraded.installation_id, installed.installation_id);
    assert_eq!(
        upgraded.installation_version,
        installed.installation_version
    );
    let replaced = service
        .resolve_executable_capability(select(APP, "1.0.0")?)
        .await?
        .into_inner();
    assert_eq!(replaced.state, State::Revoked as i32);
    assert_eq!(replaced.installation_json, edited.installation_json);
    assert!(replaced.installation_id.is_none());
    let fork = proto::SetExecutableCapabilityActivationRequest {
        expected_activation_revision: replaced.activation_revision,
        expected_release_sha256: replaced.release_sha256,
        desired_state: State::Resume.into(),
        ..command(APP, "1.0.0")
    };
    assert!(
        service
            .set_executable_capability_activation(gateway_request(fork)?)
            .await
            .is_err()
    );

    let revoke = proto::SetExecutableCapabilityActivationRequest {
        desired_state: State::Revoked.into(),
        expected_activation_revision: dependency.activation_revision,
        ..command(DEP, "1.0.0")
    };
    let revoked = service
        .set_executable_capability_activation(gateway_request(revoke)?)
        .await?
        .into_inner();
    let interrupted = service
        .resolve_executable_capability(select(APP, "2.0.0")?)
        .await?
        .into_inner();
    assert_eq!(interrupted.state, State::Revoked as i32);
    assert!(interrupted.release.is_none());
    let resume_dependency = proto::SetExecutableCapabilityActivationRequest {
        expected_activation_revision: revoked.activation_revision,
        desired_state: State::Resume.into(),
        ..command(DEP, "1.0.0")
    };
    let resumed = service
        .set_executable_capability_activation(gateway_request(
            resume_dependency.clone(),
        )?)
        .await?
        .into_inner();
    assert_eq!(resumed.installation_id, dependency.installation_id);
    assert_ne!(resumed.activation_revision, resumed.installation_id);
    assert!(
        service
            .set_executable_capability_activation(gateway_request(
                resume_dependency
            )?)
            .await
            .is_err()
    );
    let stale_dependency = service
        .resolve_executable_capability(select(APP, "2.0.0")?)
        .await?
        .into_inner();
    assert_eq!(stale_dependency.state, State::Revoked as i32);
    let repair = proto::SetExecutableCapabilityActivationRequest {
        desired_state: State::Resume.into(),
        expected_release_sha256: upgraded.release_sha256,
        expected_activation_revision: upgraded.activation_revision.clone(),
        ..command(APP, "2.0.0")
    };
    let restored = service
        .set_executable_capability_activation(gateway_request(repair)?)
        .await?
        .into_inner();
    assert_eq!(restored.state, State::Active as i32);
    assert_eq!(restored.installation_json, upgraded.installation_json);
    assert_ne!(upgraded.activation_revision, restored.activation_revision);
    assert_eq!(upgraded.installation_id, restored.installation_id);
    let intermediate = service
        .resolve_executable_capability(select(INTERMEDIATE, "1.0.0")?)
        .await?
        .into_inner();
    service
        .set_executable_capability_activation(gateway_request(
            proto::SetExecutableCapabilityActivationRequest {
                expected_release_sha256: intermediate.release_sha256,
                installation_json: Some(
                    r#"{"batch":2,"mode":"Hourly"}"#.into(),
                ),
                ..command(INTERMEDIATE, "1.0.0")
            },
        )?)
        .await?;
    let incompatible = service
        .resolve_executable_capability(select(APP, "3.0.0")?)
        .await?
        .into_inner();
    let before = store.load("tenant_a", None).await?.revision_id;
    let result = service
        .set_executable_capability_activation(gateway_request(
            proto::SetExecutableCapabilityActivationRequest {
                expected_release_sha256: incompatible.release_sha256,
                replaces_version: Some("2.0.0".into()),
                replaces_revision: restored.activation_revision,
                installation_json: Some(
                    r#"{"batch":2,"mode":"Hourly"}"#.into(),
                ),
                ..command(APP, "3.0.0")
            },
        )?)
        .await;
    assert!(result.is_err());
    assert_eq!(store.load("tenant_a", None).await?.revision_id, before);
    Ok(())
}

fn dashboard(
    id: &str,
    title: &str,
) -> Result<proto::PutAnalyticArtifactRequest> {
    let definition = serde_json::json!({
        "version":1,"title":title,
        "sources":[{"id":"obs","label":"Events","grain":"observation","input":{
            "kind":"events","ids":["event"],"start_ms":0,"end_ms":1000,"fields":["region","reading"]
        }}],
        "fields":[{"id":"region","label":"Region","source":"obs","kind":"text"},
            {"id":"reading","label":"Reading","source":"obs","kind":"decimal","unit":"m"}],
        "measures":[{"id":"avg","source":"obs","label":"Mean","field":"reading","op":"mean","unit":"m"}],
        "widgets":[{"id":"pivot","title":"By region","kind":"pivot","rows":["region"],"columns":[],"measures":["avg"]}]
    });
    Ok(proto::PutAnalyticArtifactRequest {
        tenant_id: "tenant_a".into(),
        actor_id: "alice".into(),
        artifact_id: id.into(),
        shared: false,
        expected_revision_id: None,
        definition_json: serde_json::to_vec(&definition)?,
    })
}

fn dashboard_read(
    actor: &str,
    revision: Option<&str>,
) -> proto::GetAnalyticArtifactRequest {
    proto::GetAnalyticArtifactRequest {
        tenant_id: "tenant_a".into(),
        actor_id: actor.into(),
        artifact_id: "analysis".into(),
        revision_id: revision.map(str::to_owned),
    }
}

fn dashboard_list(actor: &str) -> proto::ListAnalyticArtifactsRequest {
    proto::ListAnalyticArtifactsRequest {
        tenant_id: "tenant_a".into(),
        actor_id: actor.into(),
        after_id: None,
        limit: 1,
    }
}

#[tokio::test]
async fn dashboard_rpcs_require_gateway_before_reading_any_definition()
-> Result<()> {
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    let grpc = RegistryGrpc::new(registry).with_gateway_key(&[7; 32])?;
    for status in [
        grpc.put_analytic_artifact(Request::new(dashboard(
            "analysis", "Readings",
        )?))
        .await
        .err(),
        grpc.get_analytic_artifact(Request::new(dashboard_read(
            "alice", None,
        )))
        .await
        .err(),
        grpc.list_analytic_artifacts(Request::new(dashboard_list("alice")))
            .await
            .err(),
    ] {
        assert_eq!(status.map(|s| s.code()), Some(Code::PermissionDenied));
    }
    Ok(())
}

#[tokio::test]
async fn dashboard_restore_is_an_owner_write_with_a_fresh_revision()
-> Result<()> {
    let store = memory::MemoryStore::default();
    store.ensure_tenant("tenant_a").await?;
    store.ensure_tenant("tenant_b").await?;
    let grpc = RegistryGrpc::new(Arc::new(Registry::new(store)))
        .with_gateway_key(&[7; 32])?;
    let first = grpc
        .put_analytic_artifact(gateway_request(dashboard(
            "analysis", "Readings",
        )?)?)
        .await?
        .into_inner();
    assert!(first.previous_revision_id.is_none());
    grpc.put_analytic_artifact(gateway_request(dashboard(
        "other", "Another",
    )?)?)
    .await?;
    let mut edit = dashboard("analysis", "Shared")?;
    edit.shared = true;
    edit.expected_revision_id = Some(first.head_revision_id.clone());
    let shared = grpc
        .put_analytic_artifact(gateway_request(edit.clone())?)
        .await?
        .into_inner();
    assert_eq!(
        shared.previous_revision_id.as_ref(),
        Some(&first.head_revision_id)
    );
    let stale = grpc
        .put_analytic_artifact(gateway_request(edit.clone())?)
        .await;
    assert_eq!(stale.err().map(|s| s.code()), Some(Code::Aborted));
    let visible = grpc
        .get_analytic_artifact(gateway_request(dashboard_read("bob", None))?)
        .await?
        .into_inner();
    assert_eq!(visible, shared);
    assert!(
        grpc.get_analytic_artifact(gateway_request(dashboard_read(
            "bob",
            Some(&first.head_revision_id)
        ))?)
        .await
        .is_err()
    );
    let mut foreign = dashboard_read("alice", None);
    foreign.tenant_id = "tenant_b".into();
    assert!(
        grpc.get_analytic_artifact(gateway_request(foreign)?)
            .await
            .is_err()
    );
    edit.actor_id = "bob".into();
    edit.expected_revision_id = Some(shared.head_revision_id.clone());
    assert!(
        grpc.put_analytic_artifact(gateway_request(edit.clone())?)
            .await
            .is_err()
    );
    let old = grpc
        .get_analytic_artifact(gateway_request(dashboard_read(
            "alice",
            Some(&first.head_revision_id),
        ))?)
        .await?
        .into_inner();
    assert_eq!(old, first);
    edit.actor_id = "alice".into();
    edit.shared = false;
    edit.definition_json = old.definition_json;
    let restored = grpc
        .put_analytic_artifact(gateway_request(edit)?)
        .await?
        .into_inner();
    assert_ne!(restored.head_revision_id, first.head_revision_id);
    assert_eq!(restored.definition_json, first.definition_json);
    assert_eq!(
        restored.previous_revision_id.as_ref(),
        Some(&shared.head_revision_id)
    );
    assert!(
        grpc.get_analytic_artifact(gateway_request(dashboard_read(
            "bob",
            Some(&shared.head_revision_id)
        ))?)
        .await
        .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn dashboard_persists_pinned_coordinates_and_rejects_embedded_values()
-> Result<()> {
    let store = memory::MemoryStore::default();
    store.ensure_tenant("tenant_a").await?;
    let grpc = RegistryGrpc::new(Arc::new(Registry::new(store)))
        .with_gateway_key(&[7; 32])?;
    let mut request = dashboard("analysis", "Pinned")?;
    let mut definition: serde_json::Value =
        serde_json::from_slice(&request.definition_json)?;
    definition.as_object_mut().context("dashboard")?.insert(
        "state".into(),
        serde_json::json!({
            "pins":{"obs":"f".repeat(64)},
            "selections":[{"origin":"pivot","mode":"filter","source":"obs","field":"region","indices":[0]}],
            "collections":[]
        }),
    );
    request.definition_json = serde_json::to_vec(&definition)?;
    let saved = grpc
        .put_analytic_artifact(gateway_request(request.clone())?)
        .await?
        .into_inner();
    assert_eq!(saved.definition_json, request.definition_json);
    for id in ["__proto__", "constructor", "prototype", "1bad", "a/b"] {
        let invalid = dashboard(id, "Invalid name")?;
        let result =
            grpc.put_analytic_artifact(gateway_request(invalid)?).await;
        assert_eq!(
            result.err().map(|s| s.code()),
            Some(Code::InvalidArgument)
        );
    }
    definition
        .pointer_mut("/state/selections/0")
        .and_then(serde_json::Value::as_object_mut)
        .context("selection")?
        .insert("values".into(), serde_json::json!(["restricted"]));
    request.definition_json = serde_json::to_vec(&definition)?;
    request.expected_revision_id = Some(saved.head_revision_id.clone());
    let result = grpc.put_analytic_artifact(gateway_request(request)?).await;
    assert_eq!(result.err().map(|s| s.code()), Some(Code::InvalidArgument));
    let current = grpc
        .get_analytic_artifact(gateway_request(dashboard_read("alice", None))?)
        .await?
        .into_inner();
    assert_eq!(saved, current);
    Ok(())
}

#[tokio::test]
async fn dashboard_listing_is_bounded_and_invalid_edits_leave_it_unchanged()
-> Result<()> {
    let store = memory::MemoryStore::default();
    store.ensure_tenant("tenant_a").await?;
    let grpc = RegistryGrpc::new(Arc::new(Registry::new(store)))
        .with_gateway_key(&[7; 32])?;
    for id in ["analysis", "other"] {
        grpc.put_analytic_artifact(gateway_request(dashboard(id, "Sample")?)?)
            .await?;
    }
    let mut invalid = dashboard("third", "Unsafe")?;
    invalid.definition_json = br#"{"state":{"token":"secret"}}"#.to_vec();
    let rejected = grpc.put_analytic_artifact(gateway_request(invalid)?).await;
    assert_eq!(
        rejected.err().map(|s| s.code()),
        Some(Code::InvalidArgument)
    );
    let page = grpc
        .list_analytic_artifacts(gateway_request(dashboard_list("alice"))?)
        .await?
        .into_inner();
    assert_eq!(page.artifacts.len(), 1);
    let first = page.artifacts.first().context("missing dashboard")?;
    assert_eq!(first.artifact_id, "analysis");
    let cursor = page.next_after_id.context("missing cursor")?;
    assert_eq!(cursor, first.head_revision_id);
    assert_eq!(cursor.len(), 32);
    assert!(
        cursor
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    );
    let mut next = dashboard_list("alice");
    next.after_id = Some(cursor.clone());
    let last = grpc
        .list_analytic_artifacts(gateway_request(next)?)
        .await?
        .into_inner();
    assert_eq!(last.artifacts.len(), 1);
    assert_eq!(
        last.artifacts
            .first()
            .context("missing next dashboard")?
            .artifact_id,
        "other"
    );
    assert!(last.next_after_id.is_none());
    for (actor, value) in [
        ("bob", cursor.clone()),
        ("alice", "analysis".into()),
        ("alice", "A".repeat(32)),
    ] {
        let mut stale = dashboard_list(actor);
        stale.after_id = Some(value);
        let rejected =
            grpc.list_analytic_artifacts(gateway_request(stale)?).await;
        assert_eq!(
            rejected.err().map(|s| s.code()),
            Some(Code::InvalidArgument)
        );
    }
    let mut edit = dashboard("analysis", "Changed")?;
    edit.expected_revision_id = Some(cursor.clone());
    grpc.put_analytic_artifact(gateway_request(edit)?).await?;
    let mut stale = dashboard_list("alice");
    stale.after_id = Some(cursor);
    let rejected = grpc.list_analytic_artifacts(gateway_request(stale)?).await;
    assert_eq!(
        rejected.err().map(|s| s.code()),
        Some(Code::InvalidArgument)
    );
    let hidden = grpc
        .list_analytic_artifacts(gateway_request(dashboard_list("bob"))?)
        .await?
        .into_inner();
    assert!(hidden.artifacts.is_empty() && hidden.next_after_id.is_none());
    let mut oversized = dashboard_list("alice");
    oversized.limit = 101;
    assert!(
        grpc.list_analytic_artifacts(gateway_request(oversized)?)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn model_control_plane_requires_gateway_and_explicit_scope() -> Result<()>
{
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry.put_tenant("a").await?;
    let service = RegistryGrpc::new(registry).with_gateway_key(&[7; 32])?;
    assert_eq!(
        service
            .delete_tenant(Request::new(proto::DeleteTenantRequest {
                tenant_id: "a".into(),
                confirmation_tenant_id: "a".into(),
            }))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let request = proto::GetModelProfileRequest {
        tenant_id: "a".into(),
        platform: false,
    };
    assert_eq!(
        service
            .get_model_profile(Request::new(request.clone()))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let mut scoped = Request::new(request);
    scoped
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    let response = service.get_model_profile(scoped).await?.into_inner();
    assert_eq!(response.tenant_id, "a");
    assert!(!response.platform);
    assert!(response.profile_json.is_empty());
    assert_eq!(response.revision, "0".repeat(20));
    let mut crossed = Request::new(proto::GetModelProfileRequest {
        tenant_id: "a".into(),
        platform: true,
    });
    crossed
        .metadata_mut()
        .insert("x-galadril-registry-key", "07".repeat(32).parse()?);
    assert_eq!(
        service
            .get_model_profile(crossed)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::InvalidArgument)
    );
    Ok(())
}

#[tokio::test]
async fn operator_profile_is_revision_fenced_and_never_a_tenant() -> Result<()>
{
    let store = memory::MemoryStore::default();
    let registry = Arc::new(Registry::new(store.clone()));
    let service =
        RegistryGrpc::new(Arc::clone(&registry)).with_gateway_key(&[7; 32])?;
    let scope = || proto::GetModelProfileRequest {
        tenant_id: String::new(),
        platform: true,
    };
    let empty = service
        .get_model_profile(gateway_request(scope())?)
        .await?
        .into_inner();
    assert!(empty.profile_json.is_empty() && empty.revision.is_empty());
    assert!(!store.has_platform_models().await?);
    let bytes = serde_json::to_vec(
        &serde_json::json!({"version":1,"bindings":[],"definitions":[],"connections":[],"deployments":[]}),
    )?;
    let request = proto::PutModelProfileRequest {
        tenant_id: String::new(),
        platform: true,
        author: "owner".into(),
        expected_revision: None,
        profile_json: bytes,
    };
    assert_eq!(
        service
            .put_model_profile(Request::new(request.clone()))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    assert!(!store.has_platform_models().await?);
    let result = service
        .put_model_profile(gateway_request(request.clone())?)
        .await?
        .into_inner();
    assert!(!result.revision.is_empty());
    assert_eq!(
        result,
        service
            .get_model_profile(gateway_request(scope())?)
            .await?
            .into_inner()
    );
    assert_eq!(
        service
            .put_model_profile(gateway_request(request)?)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::Aborted)
    );
    assert!(
        registry
            .list_tenants(100, None)
            .await?
            .tenant_ids
            .is_empty()
    );
    assert!(registry.put_tenant(".platform-models").await.is_err());
    Ok(())
}

fn create_source() -> Result<proto::ChangeSourceRequest> {
    Ok(proto::ChangeSourceRequest {
        tenant_id: "a".into(),
        author: "owner".into(),
        expected_revision: "0".repeat(20),
        change_json: serde_json::to_vec(&serde_json::json!({
            "id": "sample", "action": "create",
            "spec": {
                "connector": "file", "catalog_version": "4.18.5",
                "connection": "local", "selection": "input",
                "interval_seconds": 60, "retention_days": 10,
                "classification": "internal", "purpose": "analysis",
                "group": "team", "pipeline_id": "capture",
                "revision_id": "a".repeat(20), "source_id": "reports",
                "ontology_id": "workspace.reports", "symbol_key": "workspace.reports::reports",
                "file_name": "report.csv", "media_type": "text/csv"
            }
        }))?,
    })
}

#[tokio::test]
async fn source_control_plane_requires_gateway_and_tenant_head() -> Result<()>
{
    let registry = Arc::new(Registry::new(memory::MemoryStore::default()));
    registry.put_tenant("a").await?;
    registry.put_tenant("b").await?;
    let service = RegistryGrpc::new(registry).with_gateway_key(&[7; 32])?;
    let query = proto::GetSourcesRequest {
        tenant_id: "a".into(),
    };
    assert_eq!(
        service
            .get_sources(Request::new(query.clone()))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let initial = service
        .get_sources(gateway_request(query.clone())?)
        .await?
        .into_inner();
    let mut change = create_source()?;
    assert_eq!(
        service
            .change_source(Request::new(change.clone()))
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::PermissionDenied)
    );
    let result = service
        .change_source(gateway_request(change.clone())?)
        .await?
        .into_inner();
    assert_ne!(result, initial);
    assert_eq!(
        service
            .change_source(gateway_request(change.clone())?)
            .await
            .err()
            .map(|error| error.code()),
        Some(Code::Aborted)
    );
    let sources: galadril_registry::domain::acquisition::Sources =
        serde_json::from_slice(&result.sources_json)?;
    assert_eq!(
        sources.items.first().context("missing source")?.owner,
        "owner"
    );
    change.expected_revision = sources.revision;
    change.change_json = br#"{"action":"validate","id":"sample"}"#.to_vec();
    assert!(
        service
            .change_source(gateway_request(change)?)
            .await
            .is_err()
    );
    assert_eq!(
        service
            .get_sources(gateway_request(query)?)
            .await?
            .into_inner(),
        result
    );
    let other = proto::GetSourcesRequest {
        tenant_id: "b".into(),
    };
    assert_eq!(
        service
            .get_sources(gateway_request(other)?)
            .await?
            .into_inner(),
        initial
    );
    Ok(())
}

#[tokio::test]
async fn source_commands_race_on_the_tenant_head() -> Result<()> {
    use galadril_registry::domain::acquisition::{SourceState, Sources};

    let store = memory::MemoryStore::default();
    let registry = Arc::new(Registry::new(store.clone()));
    registry.put_tenant("a").await?;
    let service = RegistryGrpc::new(registry).with_gateway_key(&[7; 32])?;
    let initial = service
        .change_source(gateway_request(create_source()?)?)
        .await?
        .into_inner();
    let draft: Sources = serde_json::from_slice(&initial.sources_json)?;
    let retire = proto::ChangeSourceRequest {
        tenant_id: "a".into(),
        author: "admin".into(),
        expected_revision: draft.revision.clone(),
        change_json: br#"{"action":"revoke","id":"sample"}"#.to_vec(),
    };
    let (left, right) = tokio::join!(
        service.change_source(gateway_request(retire.clone())?),
        service.change_source(gateway_request(retire)?)
    );
    let (success, conflict) = match (left, right) {
        (Ok(done), Err(stale)) | (Err(stale), Ok(done)) => (done, stale),
        _ => anyhow::bail!("Expected exactly one successful command"),
    };
    assert_eq!(conflict.code(), Code::Aborted);
    let committed: Sources =
        serde_json::from_slice(&success.into_inner().sources_json)?;
    let latest = committed.items.first().context("missing generation")?;
    assert_eq!(latest.version, 2);
    assert_eq!(latest.owner, "owner");
    assert_eq!(latest.state, SourceState::Revoked);
    let historical = store.load("a", Some(&draft.revision)).await?;
    let projection = serde_json::to_value(historical.state)?;
    assert_eq!(
        projection.pointer("/sources/sample"),
        Some(&serde_json::to_value(draft.items.first())?)
    );
    Ok(())
}
