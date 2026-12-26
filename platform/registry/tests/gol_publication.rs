//! Exercises GOL publication with in-memory source and artifact ports.

use std::sync::{Arc, Mutex};

use anyhow::{Result, bail, ensure};
use async_trait::async_trait;
use galadril_ontology::SymbolRef;
use galadril_ontology::archive::CompiledArchive;
use galadril_registry::application::gol::{
    GolCompileApproval, GolPublicationConfig, SaveGolOntology,
};
use galadril_registry::application::ports::publication::{
    Generation, GolArtifact, GolArtifactRepository, GolPackageArtifacts,
    MetadataProvisioner, PublicationProvenance, StagedGolPublication,
};
use galadril_registry::application::registry::Registry;
use galadril_registry::domain::gol::{GolFile, registered_external_types};

#[path = "support/memory.rs"]
mod memory;

const TENANT: &str = "tenant_a";
const ONTOLOGY: &str = "fixture.publication";
const GENERATION: &str = "0123456789abcdef0123456789abcdef";

#[derive(Clone, Default)]
struct PublicationFixture {
    events: Arc<Mutex<Vec<&'static str>>>,
}

#[async_trait]
impl GolArtifactRepository for PublicationFixture {
    async fn package(
        &self,
        tenant: &str,
        ontology: &str,
    ) -> Result<Box<dyn GolPackageArtifacts>> {
        ensure!(tenant == TENANT && ontology == ONTOLOGY);
        Ok(Box::new(self.clone()))
    }
}

#[async_trait]
impl GolPackageArtifacts for PublicationFixture {
    async fn active(&self) -> Result<Option<Generation>> {
        Ok(None)
    }

    async fn open(&self) -> Result<Box<dyn GolArtifact>> {
        bail!("fixture has no active artifact")
    }

    async fn open_generation(
        &self,
        _generation: Generation,
    ) -> Result<Box<dyn GolArtifact>> {
        bail!("fixture has no active generation")
    }

    async fn stage_with_provenance(
        &self,
        _archive: &CompiledArchive,
        expected: Option<Generation>,
        provenance: PublicationProvenance,
    ) -> Result<Box<dyn StagedGolPublication>> {
        ensure!(expected.is_none());
        self.events
            .lock()
            .map_err(|_| anyhow::anyhow!("event lock"))?
            .push("stage");
        Ok(Box::new(StagedFixture {
            fixture: self.clone(),
            provenance,
        }))
    }

    async fn deactivate(&self, _expected: Option<Generation>) -> Result<()> {
        bail!("fixture has no publication to retire")
    }
}

struct StagedFixture {
    fixture: PublicationFixture,
    provenance: PublicationProvenance,
}

#[async_trait]
impl StagedGolPublication for StagedFixture {
    fn provenance(&self) -> Option<&PublicationProvenance> {
        Some(&self.provenance)
    }

    async fn activate(self: Box<Self>) -> Result<Generation> {
        self.fixture
            .events
            .lock()
            .map_err(|_| anyhow::anyhow!("event lock"))?
            .push("activate");
        Ok(GENERATION.parse()?)
    }
}

#[async_trait]
impl MetadataProvisioner for PublicationFixture {
    async fn provision(
        &self,
        tenant: &str,
        ontology: &str,
        actor: &str,
        candidates: &[SymbolRef],
    ) -> Result<()> {
        ensure!(tenant == TENANT && ontology == ONTOLOGY && actor == "alice");
        ensure!(
            !candidates.is_empty() &&
                candidates.iter().all(|symbol| symbol
                    .key()
                    .ontology()
                    .to_string() ==
                    ONTOLOGY)
        );
        let mut events = self
            .events
            .lock()
            .map_err(|_| anyhow::anyhow!("event lock"))?;
        events.push("provision");
        ensure!(
            events.iter().filter(|event| **event == "provision").count() > 1,
            "metadata rejected"
        );
        Ok(())
    }
}

#[tokio::test]
async fn metadata_must_succeed_before_the_staged_generation_activates()
-> Result<()> {
    let fixture = PublicationFixture::default();
    let authority = serde_json::from_str(include_str!(
        "../../../infrastructure/gol/authorities.json"
    ))?;
    let registry = Registry::new(memory::MemoryStore::default()).with_gol(
        GolPublicationConfig::from_ports(
            Arc::new(fixture.clone()),
            authority,
            registered_external_types()?,
            Arc::new(fixture.clone()),
        )?,
    );
    let draft = registry.save_gol_ontology(SaveGolOntology {
        tenant_id: TENANT,
        ontology_id: ONTOLOGY,
        display_name: "Publication",
        files: vec![GolFile {
            path: "contract.gol".into(),
            text: format!(
                r#"ontology {ONTOLOGY} version "1.0.0" {{
                    entity Record {{ field title: String; }}
                    access Record {{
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
        expected_revision: None,
        origin: None,
    }).await?;
    let revision = &draft.summary.source_revision;
    let preview = registry
        .preview_gol_dependencies(TENANT, ONTOLOGY, revision, &[])
        .await?;
    let approval = GolCompileApproval {
        plan_pin: preview
            .plan_pin
            .ok_or_else(|| anyhow::anyhow!("plan unavailable"))?,
        approved_owners: Vec::new(),
    };

    let publish = || {
        registry.publish_gol_ontology(
            TENANT, ONTOLOGY, revision, None, "alice", &approval,
        )
    };
    let denied = publish().await;
    assert_eq!(
        denied.err().map(|error| error.to_string()).as_deref(),
        Some("metadata rejected")
    );
    assert_eq!(
        *fixture
            .events
            .lock()
            .map_err(|_| anyhow::anyhow!("event lock"))?,
        ["stage", "provision"]
    );

    let receipt = publish().await?;
    assert_eq!(receipt.source_revision, *revision);
    assert_eq!(receipt.generation, GENERATION);
    assert_eq!(
        *fixture
            .events
            .lock()
            .map_err(|_| anyhow::anyhow!("event lock"))?,
        ["stage", "provision", "stage", "provision", "activate"]
    );
    Ok(())
}

#[tokio::test]
async fn document_ingestion_requires_the_exact_approved_source_and_authority()
-> Result<()> {
    use galadril_registry::domain::ingestion::{
        DOCUMENT_ONTOLOGY, DOCUMENT_PATH, DOCUMENT_SOURCE,
    };
    let fixture = PublicationFixture::default();
    let authority = serde_json::from_str(include_str!(
        "../../../infrastructure/gol/authorities.json"
    ))?;
    let registry = Registry::new(memory::MemoryStore::default()).with_gol(
        GolPublicationConfig::from_ports(
            Arc::new(fixture.clone()),
            authority,
            registered_external_types()?,
            Arc::new(fixture),
        )?,
    );
    let save = |source: String| {
        registry.save_gol_ontology(SaveGolOntology {
            tenant_id: TENANT,
            ontology_id: DOCUMENT_ONTOLOGY,
            display_name: "File admission",
            files: vec![GolFile {
                path: DOCUMENT_PATH.into(),
                text: source,
            }],
            author: "alice",
            expected_revision: None,
            origin: None,
        })
    };
    assert!(
        save(DOCUMENT_SOURCE.replace("26214400", "99999999"))
            .await
            .is_err()
    );
    let root = save(DOCUMENT_SOURCE.to_owned()).await?;
    let revision = &root.summary.source_revision;
    let plan = registry
        .preview_gol_dependencies(TENANT, DOCUMENT_ONTOLOGY, revision, &[])
        .await?;
    let approval = GolCompileApproval {
        plan_pin: plan
            .plan_pin
            .ok_or_else(|| anyhow::anyhow!("missing plan"))?,
        approved_owners: vec![],
    };
    let validation = registry
        .validate_gol_ontology(TENANT, DOCUMENT_ONTOLOGY, revision, &approval)
        .await?;
    assert!(
        validation.diagnostics.is_empty(),
        "{:?}",
        validation.diagnostics
    );
    assert_eq!(validation.status, "valid");
    Ok(())
}
