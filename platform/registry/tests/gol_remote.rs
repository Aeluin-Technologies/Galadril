//! Published GOL dependency plans against an immutable source store and
//! RustFS.

use std::sync::atomic::Ordering;

use anyhow::{Context, Result, ensure};
use aws_sdk_s3::Client;
use galadril_ontology::SymbolRef;
use galadril_ontology::archive::remote::RemoteError;
use galadril_registry::domain::{PutPipeline, Registry};
use galadril_registry::gol::{GolFile, registered_external_types};
use galadril_registry::gol_service::{
    GolCompileApproval, GolDependency, GolPublication, GolPublicationConfig,
    MetadataProvisioner, SaveGolOntology,
};
use galadril_registry::state::GolBindingRecord;

#[path = "support/memory.rs"]
mod memory;
#[path = "support/rustfs.rs"]
mod rustfs;

const TENANT: &str = "tenant_a";
const UPDATED_MIDDLE: &str = "fixture.a_middle";
const LEAF: &str = "fixture.leaf";
const MIDDLE: &str = "fixture.middle";
const ROOT: &str = "fixture.root";

struct FixtureMetadata;

#[async_trait::async_trait]
impl MetadataProvisioner for FixtureMetadata {
    async fn provision(
        &self,
        tenant: &str,
        ontology: &str,
        actor: &str,
        candidates: &[SymbolRef],
    ) -> Result<()> {
        ensure!(tenant == TENANT && actor == "alice", "unexpected publisher");
        ensure!(
            !candidates.is_empty() &&
                candidates.iter().all(|symbol| symbol
                    .key()
                    .ontology()
                    .to_string() ==
                    ontology),
            "metadata must belong to the publishing package"
        );
        Ok(())
    }
}

fn registry(
    store: memory::MemoryStore,
    client: Client,
) -> Result<Registry<memory::MemoryStore>> {
    let authority = serde_json::from_str(include_str!(
        "../../../infrastructure/gol/authorities.json"
    ))?;
    Ok(Registry::new(store).with_gol(GolPublicationConfig::new(
        client,
        rustfs::BUCKET,
        authority,
        registered_external_types()?,
        std::sync::Arc::new(FixtureMetadata),
    )?))
}

fn draft<'a>(
    ontology: &'a str,
    version: &str,
    entity: &str,
    import: &str,
    expected_revision: Option<&'a str>,
) -> SaveGolOntology<'a> {
    SaveGolOntology {
        tenant_id: TENANT,
        ontology_id: ontology,
        display_name: ontology,
        files: vec![GolFile {
            path: "contract.gol".into(),
            text: format!(
                r#"ontology {ontology} version "{version}" {{
                    {import}
                    entity {entity} {{ field title: String; }}
                    access {entity} {{
                        resource: "gol_resource";
                        permission read_access {{ relation: "mailbox_owner"; cedar: "Gol::Action::\"read\""; }}
                        permission write_access {{ relation: "write"; cedar: "Gol::Action::\"write\""; }}
                        permission describe {{ relation: "describe"; cedar: "Gol::Action::\"describe\""; }}
                        permission transfer {{ relation: "mailbox_owner_transfer"; cedar: "Gol::Action::\"transfer\""; }}
                        permission execute {{ relation: "execute"; cedar: "Gol::Action::\"execute\""; }}
                    }}
                }}"#
            ),
        }],
        author: "alice",
        expected_revision,
        origin: None,
    }
}

async fn approve(
    registry: &Registry<memory::MemoryStore>,
    ontology: &str,
    revision: &str,
    owners: &[String],
) -> Result<GolCompileApproval> {
    let preview = registry
        .preview_gol_dependencies(TENANT, ontology, revision, owners)
        .await?;
    ensure!(
        preview.required_owners.is_empty(),
        "fixture plan still requires source admission"
    );
    Ok(GolCompileApproval {
        plan_pin: preview.plan_pin.context("missing dependency plan")?,
        approved_owners: owners.to_vec(),
    })
}

async fn publish(
    registry: &Registry<memory::MemoryStore>,
    ontology: &str,
    revision: &str,
    expected_generation: Option<&str>,
    owners: &[String],
) -> Result<GolPublication> {
    let approval = approve(registry, ontology, revision, owners).await?;
    let validation = registry
        .validate_gol_ontology(TENANT, ontology, revision, &approval)
        .await?;
    ensure!(
        validation.status == "valid",
        "cannot publish fixture package {ontology}: {:?}",
        validation.diagnostics
    );

    registry
        .publish_gol_ontology(
            TENANT,
            ontology,
            revision,
            expected_generation,
            "alice",
            &approval,
        )
        .await
        .with_context(|| {
            format!("failed to activate fixture package {ontology}")
        })
}

async fn transfer_pipeline(
    registry: &Registry<memory::MemoryStore>,
    pipeline: &str,
    selector: &str,
) -> Result<String> {
    let draft = registry.put_pipeline(PutPipeline {
        tenant_id: TENANT,
        pipeline_id: pipeline,
        name: "Summary",
        owner_id: "alice",
        definition: serde_json::json!({
            "sources":[{"id":"input"}],
            "pipeline":[{
                "step":"summary","type":"inference","input_from":["input"],"ontology_required":true,
                "model_requirement":{"slot":"summary","capability":"generation"},
                "params":{"gol_transfer_symbol_key":selector}
            }]
        }),
        author: "alice",
        message: "Draft",
        expected_revision_id: None,
        create_only: true,
    }).await?;
    Ok(draft.head_revision_id)
}

fn transfer_binding(pipeline: &str) -> GolBindingRecord {
    GolBindingRecord {
        pipeline_id: pipeline.into(),
        block_id: "summary".into(),
        ontology_id: LEAF.into(),
        generation: String::new(),
        source_revision: String::new(),
        symbols: vec!["fixture.leaf::Leaf".into()],
        updated_at_ms: 0,
    }
}

async fn require_republication_and_rebinding(
    writer: &Registry<memory::MemoryStore>,
    reader: &Registry<memory::MemoryStore>,
    old: &GolPublication,
    pinned_reads: &std::sync::atomic::AtomicUsize,
) -> Result<GolPublication> {
    let pipeline = "migration";
    let draft =
        transfer_pipeline(writer, pipeline, "fixture.leaf::Leaf").await?;
    let rejected = reader
        .put_binding(TENANT, &draft, transfer_binding(pipeline))
        .await
        .err()
        .context("stale archive accepted for binding")?;
    assert_eq!(rejected.to_string(), "GOL archive profile changed");
    assert!(
        reader
            .list_bindings(TENANT, Some(pipeline), None, 1)
            .await?
            .is_empty()
    );

    let (previous, pinned) = writer
        .put_binding(TENANT, &draft, transfer_binding(pipeline))
        .await?;
    assert_eq!(previous.generation, old.generation);
    let rejected = reader
        .publish_pipeline(TENANT, pipeline, &pinned)
        .await
        .err()
        .context("stale archive accepted for release")?;
    assert_eq!(rejected.to_string(), "GOL archive profile changed");

    let updated = publish(
        reader,
        LEAF,
        &old.source_revision,
        Some(&old.generation),
        &[],
    )
    .await?;
    assert_ne!(updated.generation, previous.generation);
    let rejected = reader
        .publish_pipeline(TENANT, pipeline, &pinned)
        .await
        .err()
        .context("new archive silently replaced a stale pin")?;
    assert!(matches!(
        rejected.downcast_ref::<RemoteError>(),
        Some(RemoteError::Conflict)
    ));

    let (current, revision) = reader
        .put_binding(TENANT, &pinned, transfer_binding(pipeline))
        .await?;
    assert_eq!(current.generation, updated.generation);
    assert_eq!(current.source_revision, old.source_revision);
    reader.publish_pipeline(TENANT, pipeline, &revision).await?;
    let before = pinned_reads.load(Ordering::Relaxed);
    let deployed = reader
        .gol_binding(TENANT, pipeline, &revision, "summary")
        .await?;
    assert_eq!(
        pinned_reads.load(Ordering::Relaxed) - before,
        1,
        "the deployed root and its local binding share one pinned snapshot"
    );
    assert_eq!(deployed.generation, updated.generation);
    assert_eq!(deployed.source_revision, old.source_revision);
    let historical = reader
        .list_bindings(TENANT, Some(pipeline), Some(&pinned), 1)
        .await?;
    assert!(
        matches!(historical.as_slice(), [item] if item.generation == old.generation)
    );
    Ok(updated)
}

#[tokio::test]
async fn stale_profile_remains_recompilable_but_is_unapproved() -> Result<()> {
    let fixture = rustfs::start()
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    let store = memory::MemoryStore::default();
    let pinned_reads = std::sync::Arc::clone(&store.pinned_reads);
    let writer = registry(store.clone(), fixture.client.clone())?;
    let draft = writer
        .save_gol_ontology(draft(LEAF, "1.0.0", "Leaf", "", None))
        .await?;
    let revision = &draft.summary.source_revision;
    let original = approve(&writer, LEAF, revision, &[]).await?;
    let old = publish(&writer, LEAF, revision, None, &[]).await?;

    let mut authority: galadril_registry::gol::GolAuthorityConfig =
        serde_json::from_str(include_str!(
            "../../../infrastructure/gol/authorities.json"
        ))?;
    authority.revision.sha256 = [37; 32];
    let reader = Registry::new(store).with_gol(GolPublicationConfig::new(
        rustfs::client(&fixture.endpoint),
        rustfs::BUCKET,
        authority,
        registered_external_types()?,
        std::sync::Arc::new(FixtureMetadata),
    )?);
    let stale = reader.gol_workspace(TENANT, LEAF, None).await?;
    assert_eq!(stale.summary.status, "unapproved");
    assert_eq!(
        stale.summary.active_generation.as_deref(),
        Some(old.generation.as_str())
    );
    assert!(!stale.files.is_empty());
    assert!(
        reader
            .publish_gol_ontology(
                TENANT,
                LEAF,
                revision,
                Some(&old.generation),
                "alice",
                &original
            )
            .await
            .is_err()
    );
    let updated = require_republication_and_rebinding(
        &writer,
        &reader,
        &old,
        &pinned_reads,
    )
    .await?;
    let active = reader.gol_workspace(TENANT, LEAF, None).await?;
    assert_eq!(active.summary.status, "published");
    assert_eq!(
        active.summary.active_generation.as_deref(),
        Some(updated.generation.as_str())
    );
    assert_eq!(
        writer
            .gol_workspace(TENANT, LEAF, None)
            .await?
            .summary
            .status,
        "unapproved"
    );
    Ok(())
}

#[tokio::test]
async fn stale_transitive_generation_invalidates_the_root_plan() -> Result<()>
{
    let fixture = rustfs::start()
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    let store = memory::MemoryStore::default();
    let pinned_reads = std::sync::Arc::clone(&store.pinned_reads);
    let publisher = registry(store.clone(), fixture.client.clone())?;
    let reader = registry(store, rustfs::client(&fixture.endpoint))?;

    let leaf = publisher
        .save_gol_ontology(draft(LEAF, "1.0.0", "Leaf", "", None))
        .await?;
    let leaf_revision = &leaf.summary.source_revision;
    let leaf = publish(&publisher, LEAF, leaf_revision, None, &[]).await?;

    let middle = publisher
        .save_gol_ontology(draft(
            MIDDLE,
            "1.0.0",
            "Middle",
            r#"import fixture.leaf version "1.0.0";"#,
            None,
        ))
        .await?;
    let middle_revision = &middle.summary.source_revision;
    let middle =
        publish(&publisher, MIDDLE, middle_revision, None, &[LEAF.into()])
            .await?;

    let root = publisher
        .save_gol_ontology(draft(
            ROOT,
            "1.0.0",
            "Root",
            r#"import fixture.middle version "1.0.0";"#,
            None,
        ))
        .await?;
    let root_revision = &root.summary.source_revision;
    let draft_leaf = publisher
        .save_gol_ontology(draft(
            LEAF,
            "2.0.0",
            "Leaf",
            "",
            Some(root_revision),
        ))
        .await?;
    let next_leaf_revision = &draft_leaf.summary.source_revision;

    let reads_before_preview = pinned_reads.load(Ordering::Relaxed);
    let incremental = reader
        .preview_gol_dependencies(
            TENANT,
            ROOT,
            root_revision,
            &[MIDDLE.into()],
        )
        .await?;
    assert_eq!(
        pinned_reads.load(Ordering::Relaxed) - reads_before_preview,
        3,
        "preview read only the root and the admitted published dependency"
    );
    assert_eq!(incremental.required_owners, [LEAF]);
    assert!(incremental.plan_pin.is_none());
    assert_eq!(incremental.dependencies.len(), 1);
    assert_eq!(
        incremental
            .dependencies
            .first()
            .map(|dependency| dependency.ontology_id.as_str()),
        Some(MIDDLE)
    );

    let owners = [LEAF.into(), MIDDLE.into()];
    let approval = approve(&reader, ROOT, root_revision, &owners).await?;
    let reads_before_validation = pinned_reads.load(Ordering::Relaxed);
    let original = reader
        .validate_gol_ontology(TENANT, ROOT, root_revision, &approval)
        .await?;
    assert_eq!(
        pinned_reads.load(Ordering::Relaxed) - reads_before_validation,
        4,
        "expected two pinned root reads and one source read per dependency"
    );
    assert_eq!(original.status, "valid", "{:?}", original.diagnostics);
    assert_eq!(
        original.dependencies,
        [
            GolDependency {
                ontology_id: LEAF.into(),
                generation: leaf.generation.clone(),
                source_revision: leaf.source_revision
            },
            GolDependency {
                ontology_id: MIDDLE.into(),
                generation: middle.generation,
                source_revision: middle.source_revision
            },
        ],
    );

    let next_leaf = publish(
        &publisher,
        LEAF,
        next_leaf_revision,
        Some(&leaf.generation),
        &[],
    )
    .await?;
    assert_ne!(leaf.generation, next_leaf.generation);
    let mut active_objects = rustfs::object_keys(&fixture.client)
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    active_objects.sort_unstable();

    let stale = reader
        .validate_gol_ontology(TENANT, ROOT, root_revision, &approval)
        .await?;
    assert_eq!(stale.status, "invalid");
    assert!(stale.dependencies.is_empty());
    assert!(
        stale
            .diagnostics
            .iter()
            .any(|issue| issue.code == "gol::dependency_plan")
    );

    let current = approve(&reader, ROOT, root_revision, &owners).await?;
    let conflict = reader
        .validate_gol_ontology(TENANT, ROOT, root_revision, &current)
        .await?;
    assert_eq!(conflict.status, "invalid");
    assert!(conflict.dependencies.is_empty());
    assert!(
        conflict
            .diagnostics
            .iter()
            .any(|issue| issue.code == "gol::dependency_unavailable")
    );
    assert!(
        reader
            .publish_gol_ontology(
                TENANT,
                ROOT,
                root_revision,
                None,
                "alice",
                &approval
            )
            .await
            .is_err()
    );
    let mut objects_after_rejection = rustfs::object_keys(&fixture.client)
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    objects_after_rejection.sort_unstable();
    assert_eq!(objects_after_rejection, active_objects);

    let updated_middle = publisher
        .save_gol_ontology(draft(
            UPDATED_MIDDLE,
            "1.0.0",
            "UpdatedMiddle",
            r#"import fixture.leaf version "2.0.0";"#,
            None,
        ))
        .await?;
    let updated_middle = publish(
        &publisher,
        UPDATED_MIDDLE,
        &updated_middle.summary.source_revision,
        None,
        &[LEAF.into()],
    )
    .await?;
    let conflicting_root = publisher
        .save_gol_ontology(draft(
            ROOT,
            "2.0.0",
            "Root",
            r#"import fixture.a_middle version "1.0.0";
               import fixture.middle version "1.0.0";"#,
            Some(&updated_middle.source_revision),
        ))
        .await?;
    let conflicting_revision = &conflicting_root.summary.source_revision;
    let conflicting_owners =
        [UPDATED_MIDDLE.into(), LEAF.into(), MIDDLE.into()];
    let conflicting_plan =
        approve(&reader, ROOT, conflicting_revision, &conflicting_owners)
            .await?;
    let conflict = reader
        .validate_gol_ontology(
            TENANT,
            ROOT,
            conflicting_revision,
            &conflicting_plan,
        )
        .await?;
    assert_eq!(conflict.status, "invalid");
    assert!(conflict.dependencies.is_empty());
    assert_eq!(conflict.diagnostics.len(), 1);
    assert_eq!(
        conflict
            .diagnostics
            .first()
            .map(|issue| issue.code.as_str()),
        Some("gol::dependency_unavailable")
    );

    fixture.container.stop().await?;
    Ok(())
}

#[tokio::test]
async fn model_snapshots_are_verified_before_atomic_installation() -> Result<()>
{
    use std::os::unix::fs::DirBuilderExt;
    use std::path::Path;
    use std::sync::Arc;

    use galadril_registry::adapters::model_artifacts::S3ModelArtifacts;
    use galadril_registry::domain::embedding::canonical_sha256;
    use galadril_registry::domain::models::ModelProfile;
    use galadril_registry::storage::RevisionStore;
    use serde_json::json;
    use sha2::{Digest, Sha256};
    let fixture = rustfs::start()
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    // This Docker fixture must not inherit its cleanup root from TMPDIR.
    let scratch = Path::new("/tmp").canonicalize()?;
    let name = format!("galadril-models-{}", uuid::Uuid::new_v4());
    let root = scratch.join(&name);
    std::fs::DirBuilder::new().mode(0o700).create(&root)?;
    for invalid in [
        root.join("..").join(&name),
        root.join("."),
        Path::new("/").to_owned(),
    ] {
        assert!(
            S3ModelArtifacts::new(
                fixture.client.clone(),
                rustfs::BUCKET,
                &invalid
            )
            .is_err()
        );
    }
    let store = memory::MemoryStore::default();
    let initial = store.ensure_tenant("a").await?.revision_id;
    store.ensure_tenant("b").await?;
    let registry = Registry::new(store.clone()).with_model_artifacts(
        Arc::new(S3ModelArtifacts::new(
            fixture.client.clone(),
            rustfs::BUCKET,
            &root,
        )?),
    );
    let bytes = b"GGUF\x03\x00\x00\x00data";
    let name = "Qwen3-Embedding-0.6B-Q8_0.gguf";
    let digest = format!("{:x}", Sha256::digest(bytes));
    let manifest = json!({(name):digest});
    let weights = canonical_sha256(&manifest)?;
    let profile: ModelProfile = serde_json::from_value(json!({
        "version":1,"definitions":[{"id":"encoder","model":"encoder","capabilities":["embedding"],"modalities":["text"],
        "input_schema":"text.v1","output_schema":"vector.v1","max_batch":8,"context":1024,"streaming":false,"partition":"none","composition":"single"}],
        "connections":[],"bindings":[],"deployments":[{"id":"local","definition":"encoder","revision":"v1","available":true,
            "target":{"kind":"ray","runtime":"qwen3","cpus":2,"gpus":0,"artifact":{"version":"v1","license":"Apache-2.0","weights":weights,"tokenizer":digest,"preprocessing":format!("{:x}",Sha256::digest(b"qwen3"))}}}]
    }))?;
    let put = |file: &str, data: Vec<u8>| {
        fixture
            .client
            .put_object()
            .bucket(rustfs::BUCKET)
            .key(format!("staging/tenants/a/{weights}/{file}"))
            .body(data.into())
            .send()
    };
    put("manifest.json", serde_json::to_vec(&manifest)?).await?;
    put(name, b"substitution".to_vec()).await?;
    assert!(
        registry
            .put_tenant_models("a", &initial, profile.clone(), "admin")
            .await
            .is_err()
    );
    let target = root.join("tenants/a").join(&weights);
    assert!(!target.exists());
    assert_eq!(store.load("a", None).await?.revision_id, initial);
    put(name, bytes.to_vec()).await?;
    assert!(
        registry
            .put_tenant_models("b", &initial, profile.clone(), "admin")
            .await
            .is_err()
    );
    let revision = registry
        .put_tenant_models("a", &initial, profile.clone(), "admin")
        .await?;
    assert_eq!(std::fs::read(target.join(name))?, bytes);
    put(name, b"replacement".to_vec()).await?;
    let redirected = target.join("onnx");
    std::os::unix::fs::symlink(&root, &redirected)?;
    assert!(
        registry
            .put_tenant_models("a", &revision, profile.clone(), "admin")
            .await
            .is_err()
    );
    std::fs::remove_file(redirected)?;
    let updated = registry
        .put_tenant_models("a", &revision, profile, "admin")
        .await?;
    assert_eq!(std::fs::read(target.join(name))?, bytes);
    check_generation_import(&fixture.client, &registry, &updated, &root)
        .await?;
    let other = root.join("tenants/b");
    std::fs::create_dir_all(&other)?;
    std::fs::write(other.join("owned"), b"preserve")?;
    fixture
        .client
        .put_object()
        .bucket(rustfs::BUCKET)
        .key("staging/tenants/ab/owned")
        .body(b"retain".to_vec().into())
        .send()
        .await?;
    assert!(registry.delete_tenant("a", "b").await.is_err());
    assert!(target.exists());
    registry.delete_tenant("a", "a").await?;
    assert!(!target.exists());
    assert_eq!(std::fs::read(other.join("owned"))?, b"preserve");
    let keys = rustfs::object_keys(&fixture.client)
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    assert_eq!(keys, ["staging/tenants/ab/owned"]);
    check_private_import(&fixture.client, &registry, &root).await?;
    std::fs::remove_dir_all(&root)?;
    Ok(())
}

async fn check_generation_import(
    client: &Client,
    registry: &Registry<memory::MemoryStore>,
    expected: &str,
    root: &std::path::Path,
) -> Result<()> {
    use galadril_registry::domain::embedding::canonical_sha256;
    use galadril_registry::domain::models::Capability;
    use serde_json::json;
    use sha2::{Digest, Sha256};

    let bytes = b"GGUF\x03\x00\x00\x00generation-fixture";
    let digest = format!("{:x}", Sha256::digest(bytes));
    let manifest = json!({"model.gguf":digest});
    let weights = canonical_sha256(&manifest)?;
    let put = |file: &str, data: Vec<u8>| {
        client
            .put_object()
            .bucket(rustfs::BUCKET)
            .key(format!("staging/tenants/a/{weights}/{file}"))
            .body(data.into())
            .send()
    };
    put("model.gguf", bytes.to_vec()).await?;
    put("manifest.json", serde_json::to_vec(&manifest)?).await?;
    let target = root.join("tenants/a").join(&weights);
    let profile = json!({
        "version":1,"definitions":[{"id":"chat","model":"tiny","capabilities":["generation"],"modalities":["text"],
        "input_schema":"messages.v1","output_schema":"completion.v1","max_batch":1,"context":1024,
        "streaming":false,"partition":"none","composition":"single"}],
        "connections":[],"bindings":[{"capability":"generation","deployment":"local"}],
        "deployments":[{"id":"local","definition":"chat","revision":"v1","available":true,
            "target":{"kind":"ray","runtime":"llama-gguf","cpus":2,"gpus":0,"artifact":{
            "version":"v1","license":"Apache-2.0","weights":weights,"tokenizer":digest,
            "preprocessing":format!("{:x}",Sha256::digest(b"llama-gguf"))}}}]
    });
    for (field, invalid) in [
        ("/definitions/0/max_batch", json!(2)),
        ("/definitions/0/context", json!(8193)),
        ("/definitions/0/context", json!(511)),
        ("/definitions/0/streaming", json!(true)),
        ("/definitions/0/modalities", json!(["image"])),
        (
            "/definitions/0/capabilities",
            json!(["generation", "vision"]),
        ),
        ("/deployments/0/target/gpus", json!(1)),
        (
            "/deployments/0/target/artifact/tokenizer",
            json!("a".repeat(64)),
        ),
        (
            "/deployments/0/target/artifact/preprocessing",
            json!("b".repeat(64)),
        ),
    ] {
        let mut candidate = profile.clone();
        *candidate.pointer_mut(field).context("invalid test field")? = invalid;
        assert!(
            registry
                .put_tenant_models(
                    "a",
                    expected,
                    serde_json::from_value(candidate)?,
                    "admin"
                )
                .await
                .is_err(),
            "{field}"
        );
        assert!(!target.exists());
    }
    registry
        .put_tenant_models(
            "a",
            expected,
            serde_json::from_value(profile)?,
            "admin",
        )
        .await?;
    let receipt = registry
        .resolve_model("a", Capability::Generation, "summary")
        .await?;
    assert_eq!(receipt.model(), "tiny");
    assert_eq!(std::fs::read(target.join("model.gguf"))?, bytes);
    Ok(())
}

#[tokio::test]
async fn model_transfer_must_belong_to_the_published_block_binding()
-> Result<()> {
    let fixture = rustfs::start()
        .await
        .map_err(|error| anyhow::anyhow!("{error}"))?;
    let registry =
        registry(memory::MemoryStore::default(), fixture.client.clone())?;
    let leaf = registry
        .save_gol_ontology(draft(LEAF, "1.0.0", "Leaf", "", None))
        .await?;
    publish(&registry, LEAF, &leaf.summary.source_revision, None, &[]).await?;
    for (pipeline, selector, accepted) in [
        ("foreign", "fixture.other::Leaf", false),
        ("local", "fixture.leaf::Leaf", true),
    ] {
        let draft = transfer_pipeline(&registry, pipeline, selector).await?;
        let (_, revision) = registry
            .put_binding(TENANT, &draft, transfer_binding(pipeline))
            .await?;
        let publication =
            registry.publish_pipeline(TENANT, pipeline, &revision).await;
        if accepted {
            publication?;
        } else {
            let error = publication
                .err()
                .context("Released a foreign transfer selector")?;
            ensure!(
                error.to_string().contains("unbound model selector"),
                "Unexpected rejection: {error}"
            );
        }
    }
    fixture.container.stop().await?;
    Ok(())
}

async fn check_private_import(
    client: &Client,
    registry: &Registry<memory::MemoryStore>,
    root: &std::path::Path,
) -> Result<()> {
    use std::collections::BTreeMap;

    use galadril_registry::domain::models::{Capability, ModelProfile};
    use serde_json::json;
    use sha2::{Digest, Sha256};

    let hash = |bytes: &[u8]| format!("{:x}", Sha256::digest(bytes));
    let manifest: BTreeMap<_, _> = [
        "config.json",
        "gliner_config.json",
        "model.safetensors",
        "spm.model",
        "tokenizer_config.json",
    ]
    .into_iter()
    .map(|name| (name, hash(name.as_bytes())))
    .collect();
    let bytes = serde_json::to_vec(&manifest)?;
    let weights = hash(&bytes);
    let put = |name: &str, data: Vec<u8>| {
        client
            .put_object()
            .bucket(rustfs::BUCKET)
            .key(format!("staging/platform/{weights}/{name}"))
            .body(data.into())
            .send()
    };
    for file in manifest.keys() {
        put(file, file.as_bytes().to_vec()).await?;
    }
    put("manifest.json", bytes).await?;
    let profile: ModelProfile = serde_json::from_value(json!({
        "version":1,"connections":[],
        "definitions":[{"id":"detector","model":"gliner","capabilities":["scientific"],
            "modalities":["text"],"input_schema":"private-sources","output_schema":"pseudonymized-text",
            "max_batch":1,"context":512,"streaming":false,"partition":"none","composition":"single"}],
        "deployments":[{"id":"local","definition":"detector","revision":"v1","available":true,
            "target":{"kind":"private","runtime":"gliner","artifact":{"version":"v1","license":"Apache-2.0",
            "weights":weights,"tokenizer":hash(b"spm.model"),"preprocessing":hash(b"gliner")}}}],
        "bindings":[{"slot":"document.privacy","capability":"scientific","deployment":"local"}]
    }))?;
    let revision = registry
        .put_platform_models(None, profile.clone(), "operator")
        .await?;
    let receipt = registry
        .resolve_model("b", Capability::Scientific, "document.privacy")
        .await?;
    assert_eq!(receipt.provider, "private");
    let installed = root.join("platform").join(weights);
    assert_eq!(std::fs::read_dir(&installed)?.count(), manifest.len());
    for name in manifest.keys() {
        assert_eq!(std::fs::read(installed.join(name))?, name.as_bytes());
    }
    std::fs::write(installed.join("spm.model"), b"tampered")?;
    assert!(
        registry
            .put_platform_models(Some(&revision), profile, "operator")
            .await
            .is_err()
    );
    Ok(())
}
