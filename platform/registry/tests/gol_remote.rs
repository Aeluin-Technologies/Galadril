//! Published GOL dependency plans against an immutable source store and
//! RustFS.

use std::sync::atomic::Ordering;

use anyhow::{Context, Result, ensure};
use aws_sdk_s3::Client;
use galadril_ontology::SymbolRef;
use galadril_registry::domain::Registry;
use galadril_registry::gol::{GolFile, registered_external_types};
use galadril_registry::gol_service::{
    GolCompileApproval, GolDependency, GolPublication, GolPublicationConfig,
    MetadataProvisioner, SaveGolOntology,
};

#[path = "support/memory.rs"]
mod memory;
#[path = "../../ontology/rust/tests/support/rustfs.rs"]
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
