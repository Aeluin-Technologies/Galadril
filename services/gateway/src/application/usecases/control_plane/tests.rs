//! Source authoring and catalog discovery must pass independent security
//! gates.

use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use anyhow::Result;

use super::*;
use crate::application::ports::control_plane_store::GolFile;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, audit, identity,
};

#[derive(Default)]
struct MemoryStore {
    reads: AtomicUsize,
    saves: AtomicUsize,
    publications: AtomicUsize,
    published: bool,
    imports: bool,
    installed_draft: Mutex<Option<InstalledDraft>>,
    bindings: Vec<PipelineOntologyBinding>,
    executions: Vec<PipelineExecution>,
    execution_reads: AtomicUsize,
}

struct InstalledDraft {
    origin: GolPackageOrigin,
    expected_revision: Option<String>,
    paths: Vec<String>,
}

fn summary() -> GolSummary {
    GolSummary {
        ontology_id: "communication.mail".into(),
        display_name: "Protected mail".into(),
        source_revision: "a".repeat(40),
        active_generation: None,
        active_source_revision: None,
        status: "draft".into(),
        origin: None,
    }
}

fn workspace() -> GolWorkspace {
    GolWorkspace {
        summary: summary(),
        files: vec![GolFile {
            path: "mail.gol".into(),
            text: "unfinished".into(),
        }],
        diagnostics: Vec::new(),
        dependencies: Vec::new(),
    }
}

#[async_trait::async_trait]
impl ControlPlaneStore for MemoryStore {
    async fn preview_gol_dependencies(
        &self,
        _tenant: &str,
        _id: &str,
        _revision: &str,
        _approved: &[String],
    ) -> Result<galadril_registry::gol_service::GolDependencyPreview> {
        Ok(galadril_registry::gol_service::GolDependencyPreview {
            required_owners: if self.imports {
                vec!["workspace.secret".into()]
            } else {
                Vec::new()
            },
            plan_pin: None,
            dependencies: Vec::new(),
        })
    }

    async fn gol_workspace(
        &self,
        _tenant: &str,
        _id: &str,
    ) -> Result<GolWorkspace> {
        self.reads.fetch_add(1, Ordering::Relaxed);
        Ok(workspace())
    }

    async fn save_gol_ontology(
        &self,
        _tenant: &str,
        _user: &str,
        input: GolWrite<'_>,
    ) -> Result<GolWorkspace> {
        self.saves.fetch_add(1, Ordering::Relaxed);
        if let Some(origin) = input.origin {
            *self
                .installed_draft
                .lock()
                .map_err(|_| anyhow::anyhow!("test draft lock poisoned"))? =
                Some(InstalledDraft {
                    origin,
                    expected_revision: input
                        .expected_revision
                        .map(str::to_owned),
                    paths: input
                        .files
                        .iter()
                        .map(|file| file.path.clone())
                        .collect(),
                });
        }
        Ok(workspace())
    }

    async fn list_gol_ontologies(
        &self,
        _tenant: &str,
        _limit: usize,
    ) -> Result<Vec<GolSummary>> {
        let mut item = summary();
        if self.published {
            item.active_generation = Some("c".repeat(32));
            item.active_source_revision = Some("b".repeat(40));
        }
        Ok(vec![item])
    }

    async fn publish_gol_ontology(
        &self,
        _tenant: &str,
        _user: &str,
        id: &str,
        revision: &str,
        _expected: Option<&str>,
        _approval: &galadril_registry::gol_service::GolCompileApproval,
    ) -> Result<GolPublication> {
        self.publications.fetch_add(1, Ordering::Relaxed);
        Ok(GolPublication {
            ontology_id: id.into(),
            source_revision: revision.into(),
            generation: "b".repeat(32),
        })
    }

    async fn list_ontology_bindings(
        &self,
        _tenant: &str,
        _pipeline: Option<&str>,
        _limit: usize,
    ) -> Result<Vec<PipelineOntologyBinding>> {
        Ok(self.bindings.clone())
    }

    async fn list_pipeline_executions(
        &self,
        _tenant: &str,
        _pipeline: Option<&str>,
        _limit: usize,
    ) -> Result<Vec<PipelineExecution>> {
        self.execution_reads.fetch_add(1, Ordering::Relaxed);
        Ok(self.executions.clone())
    }
}

fn binding_for(pipeline: &str) -> PipelineOntologyBinding {
    PipelineOntologyBinding {
        pipeline_id: pipeline.into(),
        block_id: "ingest".into(),
        ontology_id: "communication.mail".into(),
        generation: "c".repeat(32),
        source_revision: "b".repeat(40),
        symbols: vec!["Message".into()],
        updated_at_ms: 42,
    }
}

fn execution_for(pipeline: &str) -> PipelineExecution {
    PipelineExecution {
        idempotency_key: format!("{pipeline}/ingest"),
        command_id: "command".into(),
        correlation_id: "correlation".into(),
        pipeline_id: pipeline.into(),
        step: "ingest".into(),
        status: "succeeded".into(),
        attempt: 1,
        lease_expires_at_ms: 43,
        result: None,
        error: None,
        created_at_ms: 40,
        updated_at_ms: 42,
    }
}

#[tokio::test]
async fn pipeline_scope_excludes_unrelated_ontology_bindings() -> Result<()> {
    let selected = binding_for("mail_import");
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        Arc::new(MemoryStore {
            bindings: vec![selected.clone(), binding_for("document_import")],
            ..Default::default()
        }),
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(true)),
    );

    let bindings = service
        .ontology_bindings(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            Some("mail_import"),
            10,
        )
        .await?;

    assert_eq!(bindings, [selected]);
    Ok(())
}

#[tokio::test]
async fn pipeline_execution_listing_denies_before_reading_result_fields()
-> Result<()> {
    let store = Arc::new(MemoryStore {
        executions: vec![execution_for("mail_import")],
        ..Default::default()
    });
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    *auth
        .denied_pipeline
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization lock poisoned"))? =
        Some("mail_import".into());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        std::sync::Arc::clone(&auth) as _,
        audit,
        Arc::new(Disclosure(true)),
    );

    assert!(
        service
            .pipeline_executions(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                Some("mail_import"),
                10,
            )
            .await
            .is_err()
    );
    assert_eq!(store.execution_reads.load(Ordering::Relaxed), 0);
    let checks = auth
        .pipeline_checks
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization lock poisoned"))?;
    assert_eq!(
        checks.as_slice(),
        [(Permission::View, "mail_import".into())]
    );
    Ok(())
}

#[tokio::test]
async fn pipeline_scope_excludes_unrelated_execution_records() -> Result<()> {
    let selected = execution_for("mail_import");
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        Arc::new(MemoryStore {
            executions: vec![
                selected.clone(),
                execution_for("document_import"),
            ],
            ..Default::default()
        }),
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(true)),
    );

    let executions = service
        .pipeline_executions(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            Some("mail_import"),
            10,
        )
        .await?;

    assert_eq!(executions, [selected]);
    Ok(())
}

#[tokio::test]
async fn pipeline_scope_checks_each_catalog_pipeline_once() -> Result<()> {
    let selected = execution_for("mail_import");
    let hidden = execution_for("document_import");
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    *auth
        .denied_pipeline
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization lock poisoned"))? =
        Some(hidden.pipeline_id.clone());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        Arc::new(MemoryStore {
            executions: vec![
                selected.clone(),
                hidden.clone(),
                selected.clone(),
                hidden,
            ],
            ..Default::default()
        }),
        identity(true),
        std::sync::Arc::clone(&auth) as _,
        audit,
        Arc::new(Disclosure(true)),
    );

    let executions = service
        .pipeline_executions(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            None,
            10,
        )
        .await?;

    assert_eq!(executions, [selected.clone(), selected]);
    let checks = auth
        .pipeline_checks
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization lock poisoned"))?;
    assert_eq!(
        checks.as_slice(),
        [
            (Permission::View, "mail_import".into()),
            (Permission::View, "document_import".into()),
        ],
    );
    Ok(())
}

struct Disclosure(bool);

struct MainSourceOnly;

struct PackageCatalog(&'static str);

#[async_trait::async_trait]
impl PluginOntologyCatalog for PackageCatalog {
    async fn plugin_ontologies(&self) -> Result<Vec<PluginGolPackage>> {
        Ok(vec![PluginGolPackage {
            id: "communication.mail".into(),
            name: "Deployed mail".into(),
            version: "1.0.0".into(),
            plugin_id: "mail".into(),
            plugin_version: "1.2.0".into(),
            files: vec![GolFile {
                path: self.0.into(),
                text: "unfinished".into(),
            }],
            requires_plugins: Default::default(),
        }])
    }
}

fn package_origin(version: &str) -> GolPackageOrigin {
    GolPackageOrigin {
        plugin_id: "mail".into(),
        plugin_version: "1.2.0".into(),
        package_version: version.into(),
    }
}

#[tokio::test]
async fn package_install_rejects_invalid_file_paths_before_saving()
-> Result<()> {
    let store = Arc::new(MemoryStore::default());
    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        std::sync::Arc::clone(&auth) as _,
        audit,
        Arc::new(Disclosure(true)),
    )
    .with_plugin_catalog(Arc::new(PackageCatalog("../outside.gol")));

    assert!(
        service
            .install_gol_ontology_package(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail",
                &package_origin("1.0.0"),
                None,
            )
            .await
            .is_err()
    );
    assert_eq!(store.saves.load(Ordering::Relaxed), 0);
    assert_eq!(store.publications.load(Ordering::Relaxed), 0);
    assert!(
        auth.mutations
            .lock()
            .map_err(|_| anyhow::anyhow!("test authorization lock poisoned"))?
            .is_empty()
    );

    Ok(())
}

#[tokio::test]
async fn package_install_creates_only_a_draft_of_the_requested_version()
-> Result<()> {
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(true)),
    )
    .with_plugin_catalog(Arc::new(PackageCatalog("mail.gol")));

    assert!(
        service
            .install_gol_ontology_package(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail",
                &package_origin("2.0.0"),
                None,
            )
            .await
            .is_err()
    );
    assert_eq!(store.saves.load(Ordering::Relaxed), 0);

    let summary = service
        .install_gol_ontology_package(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            "communication.mail",
            &package_origin("1.0.0"),
            None,
        )
        .await?;
    assert_eq!(summary.status, "draft");
    assert_eq!(store.saves.load(Ordering::Relaxed), 1);
    assert_eq!(store.publications.load(Ordering::Relaxed), 0);
    let draft = store
        .installed_draft
        .lock()
        .map_err(|_| anyhow::anyhow!("test draft lock poisoned"))?
        .take()
        .context("no draft passed to Registry")?;
    assert_eq!(draft.origin, package_origin("1.0.0"));
    assert_eq!(draft.expected_revision, None);
    assert_eq!(draft.paths, ["mail.gol"]);

    Ok(())
}

#[tokio::test]
async fn package_install_upgrade_requires_source_authorization() -> Result<()>
{
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(CreationOnly),
    )
    .with_plugin_catalog(Arc::new(PackageCatalog("mail.gol")));

    assert!(
        service
            .install_gol_ontology_package(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail",
                &package_origin("1.0.0"),
                Some(&"a".repeat(40)),
            )
            .await
            .is_err()
    );
    assert_eq!(store.saves.load(Ordering::Relaxed), 0);

    Ok(())
}

#[async_trait::async_trait]
impl GolDisclosure for MainSourceOnly {
    async fn admit_creation(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _ontology: &str,
    ) -> Result<()> {
        anyhow::bail!("unused")
    }

    async fn admit_catalog(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _summary: &GolSummary,
    ) -> Result<bool> {
        Ok(false)
    }

    async fn admit_source(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        ontology: &str,
        _revision: Option<&str>,
    ) -> Result<()> {
        anyhow::ensure!(
            ontology == "communication.mail",
            "import source denied"
        );
        Ok(())
    }
}

#[tokio::test]
async fn compiling_an_import_cannot_disclose_an_unadmitted_source()
-> Result<()> {
    let store = Arc::new(MemoryStore {
        imports: true,
        ..Default::default()
    });
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(MainSourceOnly),
    );
    assert!(
        service
            .publish_gol_ontology(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail",
                &"a".repeat(40),
                None
            )
            .await
            .is_err()
    );
    assert_eq!(store.publications.load(Ordering::Relaxed), 0);
    Ok(())
}

#[async_trait::async_trait]
impl GolDisclosure for Disclosure {
    async fn admit_creation(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _ontology: &str,
    ) -> Result<()> {
        anyhow::ensure!(self.0, "creation denied");
        Ok(())
    }

    async fn admit_catalog(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _summary: &GolSummary,
    ) -> Result<bool> {
        Ok(self.0)
    }

    async fn admit_source(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _ontology: &str,
        _revision: Option<&str>,
    ) -> Result<()> {
        anyhow::ensure!(self.0, "source disclosure denied");
        Ok(())
    }
}

struct CreationOnly;

#[async_trait::async_trait]
impl GolDisclosure for CreationOnly {
    async fn admit_creation(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _ontology: &str,
    ) -> Result<()> {
        Ok(())
    }

    async fn admit_catalog(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _summary: &GolSummary,
    ) -> Result<bool> {
        Ok(true)
    }

    async fn admit_source(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _ontology: &str,
        _revision: Option<&str>,
    ) -> Result<()> {
        anyhow::bail!("source denied")
    }
}

#[tokio::test]
async fn creation_right_never_discloses_existing_source_or_draft_metadata()
-> Result<()> {
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(CreationOnly),
    );
    assert!(
        service
            .gol_workspace(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail"
            )
            .await
            .is_err()
    );
    assert_eq!(store.reads.load(Ordering::Relaxed), 0);
    let catalogs = service
        .gol_ontologies("tenant_a", "user_a", &QueryContext::default(), 100)
        .await?;
    assert!(
        catalogs.is_empty(),
        "a draft without an active generation is private source metadata"
    );
    let files = vec![GolFile {
        path: "draft.gol".into(),
        text: "ontology unfinished".into(),
    }];
    service
        .save_gol_ontology(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            GolWrite {
                ontology_id: "communication.mail",
                display_name: "Mail",
                files: &files,
                expected_revision: None,
                origin: None,
            },
        )
        .await?;
    assert_eq!(store.saves.load(Ordering::Relaxed), 1);
    Ok(())
}

#[tokio::test]
async fn readers_receive_active_publication_pins_without_draft_names_or_revisions()
-> Result<()> {
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        Arc::new(MemoryStore {
            published: true,
            ..MemoryStore::default()
        }),
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(CreationOnly),
    );
    let catalog = service
        .gol_ontologies("tenant_a", "user_a", &QueryContext::default(), 100)
        .await?;
    let item = catalog.first().context("active catalog is missing")?;
    assert_eq!(item.display_name, "communication.mail");
    assert_eq!(item.source_revision, "b".repeat(40));
    assert_eq!(item.status, "published");
    Ok(())
}

#[tokio::test]
async fn source_read_requires_edit_and_the_shared_disclosure_gate_before_storage()
-> Result<()> {
    for (deny_edit, disclosure) in [(true, true), (false, false)] {
        let store = Arc::new(MemoryStore::default());
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        if deny_edit {
            auth.denied_permissions
                .lock()
                .map_err(|_| anyhow::anyhow!("poisoned test authorization"))?
                .push(Permission::Edit);
        }
        let (audit, _) = audit();
        let service = ControlPlaneService::new(
            std::sync::Arc::clone(&store) as _,
            identity(true),
            auth,
            audit,
            Arc::new(Disclosure(disclosure)),
        );
        assert!(
            service
                .gol_workspace(
                    "tenant_a",
                    "user_a",
                    &QueryContext::default(),
                    "communication.mail"
                )
                .await
                .is_err()
        );
        assert_eq!(store.reads.load(Ordering::Relaxed), 0);
    }
    Ok(())
}

#[tokio::test]
async fn coarse_view_never_discloses_a_catalog_denied_by_ifc() -> Result<()> {
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        Arc::new(MemoryStore::default()),
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(false)),
    );
    assert!(
        service
            .gol_ontologies(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                100
            )
            .await?
            .is_empty()
    );
    Ok(())
}

#[tokio::test]
async fn source_saves_require_the_specific_permission_and_do_not_parse_drafts()
-> Result<()> {
    for (permission, expected) in [
        (Permission::CreateOntology, None),
        (
            Permission::Edit,
            Some("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
        ),
    ] {
        let store = Arc::new(MemoryStore::default());
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        auth.denied_permissions
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test authorization"))?
            .push(permission);
        let (audit, _) = audit();
        let service = ControlPlaneService::new(
            std::sync::Arc::clone(&store) as _,
            identity(true),
            auth,
            audit,
            Arc::new(Disclosure(true)),
        );
        let files = vec![GolFile {
            path: "draft.gol".into(),
            text: "ontology unfinished".into(),
        }];
        assert!(
            service
                .save_gol_ontology(
                    "tenant_a",
                    "user_a",
                    &QueryContext::default(),
                    GolWrite {
                        ontology_id: "communication.mail",
                        display_name: "Mail",
                        files: &files,
                        expected_revision: expected,
                        origin: None,
                    }
                )
                .await
                .is_err()
        );
        assert_eq!(store.saves.load(Ordering::Relaxed), 0);
    }
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(true)),
    );
    let files = vec![GolFile {
        path: "draft.gol".into(),
        text: "ontology unfinished".into(),
    }];
    service
        .save_gol_ontology(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            GolWrite {
                ontology_id: "communication.mail",
                display_name: "Mail",
                files: &files,
                expected_revision: None,
                origin: None,
            },
        )
        .await?;
    assert_eq!(store.saves.load(Ordering::Relaxed), 1);
    Ok(())
}

#[tokio::test]
async fn publication_denial_has_no_registry_side_effect() -> Result<()> {
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(Disclosure(false)),
    );
    assert!(
        service
            .publish_gol_ontology(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                "communication.mail",
                &"a".repeat(40),
                None
            )
            .await
            .is_err()
    );
    assert_eq!(store.publications.load(Ordering::Relaxed), 0);
    Ok(())
}

#[tokio::test]
async fn management_hints_require_creation_or_source_admission_without_loading_source()
-> Result<()> {
    let store = Arc::new(MemoryStore::default());
    let (audit, _) = audit();
    let service = ControlPlaneService::new(
        std::sync::Arc::clone(&store) as _,
        identity(true),
        TestAuthorization::new(AuthorizationDecision::Allow),
        audit,
        Arc::new(CreationOnly),
    );
    assert!(
        service
            .gol_can_manage(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                None,
                Permission::CreateOntology
            )
            .await?
    );
    assert!(
        !service
            .gol_can_manage(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                Some("communication.mail"),
                Permission::Edit
            )
            .await?
    );
    assert_eq!(store.reads.load(Ordering::Relaxed), 0);
    Ok(())
}
