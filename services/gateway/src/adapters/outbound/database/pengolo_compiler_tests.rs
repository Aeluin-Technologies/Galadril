//! Compiler authority and publication contracts over the RLS-aware store.

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use galadril_document_compiler::domain::{Asset, Template};
use galadril_document_compiler::tools::{CompileInput, TemplateDraft};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use testcontainers_modules::testcontainers::{ContainerAsync, ImageExt as _};
use tokio::sync::Notify;

use super::*;
use crate::adapters::outbound::database::connection::Database;
use crate::adapters::outbound::database::iam::PgIamStore;
use crate::adapters::outbound::database::pengolo::PgPengoloStore;
use crate::adapters::outbound::scribe::DisabledScribeAgent;
use crate::application::ports::conversation_agent::{
    AgentRequest, AgentStream,
};
use crate::application::ports::pengolo_store::FileChunks;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, identity,
};

const TENANT: &str = "tenant_a";
const ACTOR: &str = "alice";

#[derive(Default)]
struct TemplateRelationships(Mutex<Vec<AccessTuple>>);

#[async_trait::async_trait]
impl AccessStore for TemplateRelationships {
    async fn tuples(&self, _: &str, _: usize) -> Result<Vec<AccessTuple>> {
        anyhow::bail!("unexpected relationship enumeration")
    }

    async fn set(
        &self,
        tenant: &str,
        tuple: &AccessTuple,
        enabled: bool,
    ) -> Result<()> {
        assert_eq!(tenant, TENANT);
        assert!(enabled);
        self.0
            .lock()
            .map_err(|_| anyhow::anyhow!("template relationships poisoned"))?
            .push(tuple.clone());
        Ok(())
    }
}

#[derive(Default)]
struct PublicationObjects {
    pause_next_write: AtomicBool,
    write_started: Notify,
    resume_write: Notify,
    writes: AtomicUsize,
    promotions: AtomicUsize,
    archive: Mutex<Vec<u8>>,
}

#[async_trait::async_trait]
impl PengoloObjects for PublicationObjects {
    async fn write_staging(
        &self,
        file: &StagedFile<'_>,
        bytes: axum::body::Bytes,
    ) -> Result<()> {
        assert_eq!(file.tenant, TENANT);
        assert_eq!(file.owner, ACTOR);
        match file.mime {
            "application/pdf" => assert!(bytes.starts_with(b"%PDF-")),
            "application/zip" => {
                self.archive
                    .lock()
                    .map_err(|_| anyhow::anyhow!("archive fixture poisoned"))?
                    .extend_from_slice(&bytes);
            },
            mime => anyhow::bail!("unexpected stored media type: {mime}"),
        }
        assert_eq!(file.size, i64::try_from(bytes.len())?);
        assert_eq!(
            file.checksum,
            base64::engine::general_purpose::STANDARD
                .encode(sha2::Sha256::digest(&bytes))
        );
        self.writes.fetch_add(1, Ordering::Relaxed);
        if self.pause_next_write.swap(false, Ordering::Relaxed) {
            self.write_started.notify_one();
            self.resume_write.notified().await;
        }
        Ok(())
    }

    async fn upload_url(
        &self,
        _: &StagedFile<'_>,
    ) -> Result<(String, std::collections::BTreeMap<String, String>)> {
        anyhow::bail!("unexpected upload URL")
    }

    async fn finalize(&self, _: &StagedFile<'_>) -> Result<i64> {
        self.promotions.fetch_add(1, Ordering::Relaxed);
        Ok(now())
    }

    async fn delete_staging(&self, _: &str) -> Result<()> {
        anyhow::bail!("unexpected staging deletion")
    }

    async fn read(&self, _: &str, _: &str) -> Result<FileChunks> {
        anyhow::bail!("unexpected storage read")
    }

    async fn download_url(&self, _: &str, _: &str, _: u64) -> Result<String> {
        anyhow::bail!("unexpected storage download URL")
    }

    async fn delete(&self, _: &str) -> Result<()> {
        anyhow::bail!("unexpected object deletion")
    }
}

struct Workspace {
    service: PengoloService,
    store: Arc<PgPengoloStore>,
    objects: Arc<PublicationObjects>,
    project: Record,
    auth: Arc<TestAuthorization>,
    relationships: Arc<TemplateRelationships>,
    _postgres: ContainerAsync<Postgres>,
}

impl Workspace {
    async fn start() -> Result<Self> {
        Self::start_with_project(json!({"executionContext":"private-case"}))
            .await
    }

    async fn start_with_project(project_data: Value) -> Result<Self> {
        Self::start_with_agent(project_data, Arc::new(DisabledScribeAgent))
            .await
    }

    async fn start_with_agent(
        project_data: Value,
        agent: Arc<dyn ConversationAgent>,
    ) -> Result<Self> {
        let postgres = Postgres::default()
            .with_init_sql(
                b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;"
                    .to_vec(),
            )
            .with_tag("18.6-alpine")
            .start()
            .await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            postgres.get_host().await?,
            postgres.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let store = Arc::new(PgPengoloStore::new(database.clone()));
        let project = Record {
            id: "a".repeat(32),
            owner_id: ACTOR.into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: now(),
            data: project_data,
        };
        store
            .save(TENANT, Collection::Project, &project, false, None)
            .await?;
        let objects = Arc::new(PublicationObjects::default());
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        let relationships = Arc::new(TemplateRelationships::default());
        let service = PengoloService::new(
            Arc::clone(&store) as _,
            agent,
            Arc::clone(&objects) as _,
            identity(true),
            Arc::clone(&auth) as _,
            Arc::new(PgIamStore::new(database)),
            Arc::clone(&relationships) as _,
        )
        .with_uploads(
            Arc::new(
                crate::application::ports::upload_journal::fixture::Policy,
            ),
            crate::application::test_support::audit().0,
        );
        Ok(Self {
            service,
            store,
            objects,
            project,
            auth,
            relationships,
            _postgres: postgres,
        })
    }

    async fn scope(&self) -> Result<CompilerExecution> {
        let context = QueryContext::default();
        let actor = Principal {
            tenant: TENANT,
            user: ACTOR,
            context: &context,
        };
        self.service
            .compiler_workspace(
                &actor,
                Some(&self.project.id),
                "workspace-execution",
            )
            .await
    }

    async fn revoke_origin(&self) -> Result<Record> {
        let tombstone = Record {
            data: json!({"deleted":true}),
            ..self.project.clone()
        };
        self.store
            .save(
                TENANT,
                Collection::Project,
                &tombstone,
                false,
                Some(self.project.revision),
            )
            .await
    }
}

fn artifact(job: &str) -> CompiledArtifact<'_> {
    CompiledArtifact {
        id: job,
        name: "decision.pdf",
        mime: "application/pdf",
        bytes: b"%PDF-1.7\n".to_vec(),
    }
}

#[tokio::test]
async fn ready_compiler_artifacts_require_live_origin_access_on_replay()
-> Result<()> {
    let workspace = Workspace::start().await?;
    let scope = workspace.scope().await?;
    let job = "b".repeat(64);
    let response = workspace
        .service
        .publish_compiler_artifact(&scope, artifact(&job))
        .await?;
    let file_id = response
        .pointer("/file/id")
        .and_then(Value::as_str)
        .context("missing file ID")?;
    let record = workspace
        .store
        .get(TENANT, Collection::File, file_id, false)
        .await?
        .context("missing published file")?;
    assert_eq!(record.project_id, None);
    assert_eq!(
        record.data.get("compilerConfidential"),
        Some(&Value::Bool(true))
    );
    assert!(response.pointer("/file/data/key").is_none());
    assert!(response.pointer("/file/data/stagingKey").is_none());

    assert_eq!(
        workspace
            .service
            .publish_compiler_artifact(&scope, artifact(&job))
            .await?,
        response
    );
    assert_eq!(workspace.objects.writes.load(Ordering::Relaxed), 1);
    assert_eq!(workspace.objects.promotions.load(Ordering::Relaxed), 1);

    workspace.revoke_origin().await?;
    assert!(
        workspace
            .service
            .publish_compiler_artifact(&scope, artifact(&job))
            .await
            .is_err_and(|error| error.to_string() == "Project unavailable")
    );
    assert_eq!(workspace.objects.writes.load(Ordering::Relaxed), 1);
    Ok(())
}

#[tokio::test]
async fn cancelling_staging_leaves_one_replayable_reservation() -> Result<()> {
    let workspace = Workspace::start().await?;
    let scope = workspace.scope().await?;
    let job = "c".repeat(64);
    workspace
        .objects
        .pause_next_write
        .store(true, Ordering::Relaxed);
    {
        let request = workspace
            .service
            .publish_compiler_artifact(&scope, artifact(&job));
        tokio::select! {
            result = request => anyhow::bail!("publication completed while staging was blocked: {result:?}"),
            result = tokio::time::timeout(Duration::from_secs(10), workspace.objects.write_started.notified()) => result?,
        }
    }

    let files = workspace
        .store
        .list(TENANT, Collection::File, None, 2)
        .await?;
    let [reserved] = files.as_slice() else {
        anyhow::bail!("exactly one pending reservation expected")
    };
    assert_eq!(
        reserved.data.get("status").and_then(Value::as_str),
        Some("uploading")
    );
    assert_eq!(workspace.objects.promotions.load(Ordering::Relaxed), 0);
    let response = workspace
        .service
        .publish_compiler_artifact(&scope, artifact(&job))
        .await?;
    assert_eq!(
        response.pointer("/file/id").and_then(Value::as_str),
        Some(reserved.id.as_str())
    );
    assert_eq!(workspace.objects.writes.load(Ordering::Relaxed), 2);
    assert_eq!(workspace.objects.promotions.load(Ordering::Relaxed), 1);
    Ok(())
}

#[tokio::test]
async fn revoking_origin_during_staging_stops_promotion() -> Result<()> {
    let workspace = Workspace::start().await?;
    let scope = workspace.scope().await?;
    let job = "d".repeat(64);
    workspace
        .objects
        .pause_next_write
        .store(true, Ordering::Relaxed);
    let request = workspace
        .service
        .publish_compiler_artifact(&scope, artifact(&job));
    tokio::pin!(request);
    tokio::select! {
        result = &mut request => anyhow::bail!("publication completed while staging was blocked: {result:?}"),
        result = tokio::time::timeout(Duration::from_secs(10), workspace.objects.write_started.notified()) => result?,
    }

    workspace.revoke_origin().await?;
    workspace.objects.resume_write.notify_one();
    assert!(
        request
            .await
            .is_err_and(|error| error.to_string() == "Project unavailable")
    );
    assert_eq!(workspace.objects.promotions.load(Ordering::Relaxed), 0);
    Ok(())
}

#[tokio::test]
async fn persisted_compiler_delegation_follows_generation_lifecycle()
-> Result<()> {
    let workspace = Workspace::start().await?;
    let context = QueryContext::default();
    let actor = Principal {
        tenant: TENANT,
        user: ACTOR,
        context: &context,
    };
    let input = SendInput::parse(json!({
        "idempotencyKey":"12345678-1234-1234-1234-123456789abc",
        "prompt":"Prepare the decision",
        "modelAlias":"local",
        "temporary":true,
    }))?;
    let capability = "e".repeat(64);
    let reservation = workspace
        .store
        .reserve(TENANT, ACTOR, &input, &capability)
        .await?;
    let mut generation = reservation.generation;
    let revision = generation.revision;
    generation
        .data
        .as_object_mut()
        .context("missing generation data")?
        .insert("authorization".into(), serde_json::to_value(&context)?);
    let generation = workspace
        .store
        .save(
            TENANT,
            Collection::Generation,
            &generation,
            true,
            Some(revision),
        )
        .await?;

    let authorization = AuthorizationRequest {
        action: Action::PublishPdf,
        template: None,
    };
    let grant = workspace
        .service
        .authorize_compiler(&capability, &authorization)
        .await?;
    assert_eq!(grant.tenant, TENANT);
    assert_eq!(grant.actor, ACTOR);
    assert_eq!(grant.generation, generation.id);
    assert_eq!(
        grant.temporary_session.as_deref(),
        Some(reservation.chat.id.as_str())
    );

    let job = "f".repeat(64);
    let artifact = workspace
        .service
        .save_compiled_artifact(
            &actor,
            &generation,
            &capability,
            artifact(&job),
        )
        .await?;
    let file_id = artifact
        .pointer("/file/id")
        .and_then(Value::as_str)
        .context("missing file ID")?;
    let stored = workspace
        .store
        .get(TENANT, Collection::Generation, &generation.id, true)
        .await?
        .context("missing generation after publication")?;
    assert_eq!(stored.data.get("artifactIds"), Some(&json!([file_id])));
    assert_eq!(workspace.objects.promotions.load(Ordering::Relaxed), 1);

    workspace
        .store
        .append(
            TENANT,
            &generation.id,
            true,
            &OutputEvent {
                sequence: 1,
                kind: "cancelled".into(),
                content: String::new(),
            },
        )
        .await?;
    assert!(
        workspace
            .service
            .authorize_compiler(&capability, &authorization)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn template_creation_records_only_the_authorized_library_relationships()
-> Result<()> {
    let workspace = Workspace::start().await?;
    let scope = workspace.scope().await?;
    let template_id = "1".repeat(32);
    let mut request = AuthorizationRequest {
        action: Action::Create,
        template: Some(TemplatePolicy {
            version: String::new(),
            id: template_id.clone(),
            scope: Scope::Project,
            owner: ACTOR.into(),
            project: Some(workspace.project.id.clone()),
            plugin: None,
        }),
    };

    workspace
        .service
        .authorize_compiler_execution(&scope, &request)
        .await?;
    let policy = request.template.as_mut().context("missing template")?;
    policy.scope = Scope::Tenant;
    policy.project = None;
    workspace
        .service
        .authorize_compiler_execution(&scope, &request)
        .await?;
    let policy = request.template.as_mut().context("missing template")?;
    policy.scope = Scope::Plugin;
    policy.plugin = Some("uninstalled-plugin".into());
    assert!(
        workspace
            .service
            .authorize_compiler_execution(&scope, &request)
            .await
            .is_err_and(|error| error.to_string() ==
                "Plugin template is not installed")
    );

    let relationships = workspace
        .relationships
        .0
        .lock()
        .map_err(|_| anyhow::anyhow!("template relationships poisoned"))?;
    let subjects: Vec<_> = relationships
        .iter()
        .map(|edge| {
            assert_eq!(edge.resource_id, template_id);
            assert_eq!(edge.resource_type, "document_template");
            (
                edge.relation.as_str(),
                edge.subject_type.as_str(),
                edge.subject_id.as_str(),
            )
        })
        .collect();
    assert_eq!(
        subjects,
        [
            ("parent", "tenant", TENANT),
            ("owner", "user", ACTOR),
            ("library", "project", workspace.project.id.as_str()),
            ("parent", "tenant", TENANT),
            ("owner", "user", ACTOR),
            ("tenant_access", "tenant", TENANT),
        ]
    );
    Ok(())
}

#[tokio::test]
async fn template_access_checks_permission_library_and_plugin_installation()
-> Result<()> {
    let workspace = Workspace::start().await?;
    let scope = workspace.scope().await?;
    let mut request = AuthorizationRequest {
        action: Action::Use,
        template: Some(TemplatePolicy {
            version: String::new(),
            id: "2".repeat(32),
            scope: Scope::Project,
            owner: ACTOR.into(),
            project: Some(workspace.project.id.clone()),
            plugin: None,
        }),
    };
    workspace
        .service
        .authorize_compiler_execution(&scope, &request)
        .await?;

    request.action = Action::Edit;
    workspace
        .auth
        .denied_permissions
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization poisoned"))?
        .push(Permission::Edit);
    assert!(
        workspace
            .service
            .authorize_compiler_execution(&scope, &request)
            .await
            .is_err_and(
                |error| error.to_string() == "Template permission denied"
            )
    );

    request.action = Action::Bind;
    assert!(
        workspace
            .service
            .authorize_compiler_execution(&scope, &request)
            .await
            .is_err_and(|error| error.to_string() ==
                "Bindings require a published plugin template")
    );

    request.action = Action::Use;
    let policy = request.template.as_mut().context("missing template")?;
    policy.project = Some("3".repeat(32));
    assert!(
        workspace
            .service
            .authorize_compiler_execution(&scope, &request)
            .await
            .is_err_and(|error| error.to_string() ==
                "Project template is outside the generation library")
    );

    let policy = request.template.as_mut().context("missing template")?;
    policy.project = None;
    policy.scope = Scope::Plugin;
    policy.plugin = Some("uninstalled-plugin".into());
    assert!(
        workspace
            .service
            .authorize_compiler_execution(&scope, &request)
            .await
            .is_err_and(|error| error.to_string() ==
                "Plugin template no longer installed")
    );
    Ok(())
}

/// Opaque compiler fixture that records port operations in call order.
#[derive(Default)]
struct ArchiveCompiler {
    calls: Mutex<Vec<String>>,
    unavailable_job: Option<String>,
    returned_template_id: Option<String>,
}

impl ArchiveCompiler {
    fn record(&self, call: String) -> Result<()> {
        self.calls
            .lock()
            .map_err(|_| anyhow::anyhow!("compiler calls poisoned"))?
            .push(call);
        Ok(())
    }

    fn take_calls(&self) -> Result<Vec<String>> {
        Ok(std::mem::take(
            &mut *self
                .calls
                .lock()
                .map_err(|_| anyhow::anyhow!("compiler calls poisoned"))?,
        ))
    }
}

#[async_trait::async_trait]
impl DocumentCompiler for ArchiveCompiler {
    async fn templates(
        &self,
        capability: &str,
        operation: TemplateOperation,
    ) -> Result<Value> {
        assert_eq!(capability, "compiler-delegation");
        match operation {
            TemplateOperation::List { after } => {
                self.record(format!("list/{after}"))?;
                Ok(json!({"items":[]}))
            },
            TemplateOperation::Put { template } => {
                let id =
                    template.id.context("missing requested template ID")?;
                assert_eq!(template.scope, Scope::Plugin);
                assert_eq!(template.plugin.as_deref(), Some("example-plugin"));
                assert!(template.project.is_none());
                self.record(format!("put/{id}"))?;
                Ok(json!({
                    "template_id":self.returned_template_id.as_deref().unwrap_or(&id),
                    "version":"9".repeat(64),
                }))
            },
            TemplateOperation::Publish {
                template_id,
                version,
            } => {
                self.record(format!("publish/{template_id}/{version}"))?;
                Ok(json!({"published":true}))
            },
            _ => anyhow::bail!("unexpected template operation"),
        }
    }

    async fn compile(&self, _: &str, _: CompileInput) -> Result<Value> {
        anyhow::bail!("unexpected compile")
    }

    async fn job(&self, _: &str, _: &str, _: bool) -> Result<Value> {
        anyhow::bail!("unexpected job status")
    }

    async fn template(
        &self,
        capability: &str,
        id: &str,
        version: &str,
    ) -> Result<Template> {
        assert_eq!(capability, "compiler-delegation");
        self.record(format!("read/{id}/{version}"))?;
        Ok(Template {
            id: id.into(),
            version: version.into(),
            name: "Decision".into(),
            description: String::new(),
            scope: Scope::Personal,
            owner: ACTOR.into(),
            project: None,
            plugin: None,
            entrypoint: "draft.tex".into(),
            assets: vec![Asset {
                path: "draft.tex".into(),
                data: b"AUTHORIZED-DRAFT".to_vec(),
            }],
            variables: Default::default(),
        })
    }

    async fn pdf(&self, capability: &str, id: &str) -> Result<Vec<u8>> {
        assert_eq!(capability, "compiler-delegation");
        self.record(format!("pdf/{id}"))?;
        ensure!(
            self.unavailable_job.as_deref() != Some(id),
            "Compilation result unavailable"
        );
        Ok(b"%PDF-1.7\n".to_vec())
    }
}

#[tokio::test]
async fn withdrawn_template_origin_blocks_the_compiler_port() -> Result<()> {
    let workspace =
        Workspace::start_with_project(json!({"contextMode":"personal"}))
            .await?;
    let scope = workspace.scope().await?;
    let compiler = ArchiveCompiler::default();
    let list = || TemplateOperation::List {
        after: "cursor".into(),
    };
    let response = workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            list(),
        )
        .await?;
    assert_eq!(response, json!({"items":[]}));
    assert_eq!(compiler.take_calls()?, ["list/cursor"]);

    workspace.revoke_origin().await?;
    assert!(
        workspace
            .service
            .compiler_templates_execution(
                &scope,
                "compiler-delegation",
                &compiler,
                list()
            )
            .await
            .is_err_and(|error| error.to_string() == "Project unavailable")
    );
    assert!(compiler.take_calls()?.is_empty());
    Ok(())
}

#[tokio::test]
async fn withdrawn_archive_origin_blocks_pdf_reads() -> Result<()> {
    let workspace =
        Workspace::start_with_project(json!({"contextMode":"personal"}))
            .await?;
    let scope = workspace.scope().await?;
    workspace.revoke_origin().await?;
    let jobs = ["1".repeat(64), "2".repeat(64)];
    let compiler = ArchiveCompiler::default();
    assert!(
        workspace
            .service
            .save_compiled_batch_execution(
                &scope,
                "compiler-delegation",
                &compiler,
                &jobs,
                "decisions.zip"
            )
            .await
            .is_err_and(|error| error.to_string() == "Project unavailable")
    );
    assert!(compiler.take_calls()?.is_empty());
    assert_eq!(workspace.objects.writes.load(Ordering::Relaxed), 0);
    Ok(())
}

#[tokio::test]
async fn failed_pdf_read_never_reserves_partial_archive_and_retry_can_finish()
-> Result<()> {
    let workspace =
        Workspace::start_with_project(json!({"contextMode":"personal"}))
            .await?;
    let scope = workspace.scope().await?;
    let jobs = ["1".repeat(64), "2".repeat(64)];
    let compiler = ArchiveCompiler {
        unavailable_job: jobs.last().cloned(),
        ..ArchiveCompiler::default()
    };
    let expected_reads = jobs.each_ref().map(|job| format!("pdf/{job}"));
    assert!(
        workspace
            .service
            .save_compiled_batch_execution(
                &scope,
                "compiler-delegation",
                &compiler,
                &jobs,
                "decisions.zip"
            )
            .await
            .is_err_and(
                |error| error.to_string() == "Compilation result unavailable"
            )
    );
    assert_eq!(compiler.take_calls()?, expected_reads);
    assert!(
        workspace
            .store
            .list(TENANT, Collection::File, None, 2)
            .await?
            .is_empty()
    );

    let compiler = ArchiveCompiler::default();
    let response = workspace
        .service
        .save_compiled_batch_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            &jobs,
            "decisions.zip",
        )
        .await?;
    assert_eq!(compiler.take_calls()?, expected_reads);
    assert_eq!(
        response.pointer("/file/data/mime").and_then(Value::as_str),
        Some("application/zip")
    );
    assert!(response.pointer("/file/data/key").is_none());
    let bytes = workspace
        .objects
        .archive
        .lock()
        .map_err(|_| anyhow::anyhow!("archive fixture poisoned"))?;
    assert!(bytes.starts_with(b"PK\x03\x04"));
    for entry in [b"document-1.pdf", b"document-2.pdf"] {
        assert!(bytes.windows(entry.len()).any(|name| name == entry));
    }
    Ok(())
}

#[tokio::test]
async fn export_selects_requested_assets_and_rejects_missing_paths()
-> Result<()> {
    let workspace =
        Workspace::start_with_project(json!({"contextMode":"personal"}))
            .await?;
    let scope = workspace.scope().await?;
    let compiler = ArchiveCompiler::default();
    let template_id = "3".repeat(32);
    let version = "4".repeat(64);
    let export = |path: &str| TemplateOperation::Export {
        template_id: template_id.clone(),
        version: version.clone(),
        paths: vec![path.into()],
        name: "decision.zip".into(),
    };
    assert!(workspace.service.compiler_templates_execution(&scope, "compiler-delegation", &compiler, export("missing.tex")).await.is_err_and(|error| error.to_string() == "Export file unavailable"));
    assert_eq!(workspace.objects.writes.load(Ordering::Relaxed), 0);
    let response = workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            export("draft.tex"),
        )
        .await?;
    assert_eq!(
        response.pointer("/file/data/mime").and_then(Value::as_str),
        Some("application/zip")
    );
    assert_eq!(
        compiler.take_calls()?,
        vec![format!("read/{template_id}/{version}"); 2]
    );
    let bytes = workspace
        .objects
        .archive
        .lock()
        .map_err(|_| anyhow::anyhow!("archive fixture poisoned"))?;
    assert!(
        bytes
            .windows(b"AUTHORIZED-DRAFT".len())
            .any(|data| data == b"AUTHORIZED-DRAFT")
    );
    Ok(())
}

struct InstalledTemplates;

#[async_trait::async_trait]
impl ConversationAgent for InstalledTemplates {
    async fn models(&self) -> Result<AgentModelCatalog> {
        Ok(AgentModelCatalog::default())
    }

    async fn start(&self, _: AgentRequest<'_>) -> Result<AgentStream> {
        anyhow::bail!("unexpected agent start")
    }

    async fn capabilities(&self) -> Result<CapabilityCatalog> {
        Ok(serde_json::from_value(json!({
            "schema_version":1,
            "capabilities":[{
                "id":"example.capability",
                "plugin_id":"example-plugin",
                "plugin_version":"1.0.0",
                "kind":"mcp",
                "targets":[],
                "name":"Example",
                "description":"Fixture with a private context",
                "parameters_schema":{},
                "execution_profile":{"contexts":[{"id":"private-case","name":"Private case"}]},
            }],
        }))?)
    }

    async fn document_templates(&self) -> Result<Vec<PluginTemplate>> {
        let installed =
            |key: &str, execution_context: Option<&str>| PluginTemplate {
                plugin_id: "example-plugin".into(),
                plugin_version: "1.0.0".into(),
                key: key.into(),
                execution_context: execution_context.map(str::to_owned),
                template: TemplateDraft {
                    id: None,
                    name: "Decision".into(),
                    description: String::new(),
                    scope: Scope::Personal,
                    project: None,
                    plugin: None,
                    entrypoint: "draft.tex".into(),
                    assets: Vec::new(),
                    variables: Default::default(),
                },
            };
        Ok(vec![
            installed("basic", None),
            installed("restricted", Some("private-case")),
        ])
    }
}

#[tokio::test]
async fn plugin_list_reconciles_allowed_template_and_requires_matching_receipt()
-> Result<()> {
    let workspace = Workspace::start_with_agent(
        json!({"contextMode":"personal"}),
        Arc::new(InstalledTemplates),
    )
    .await?;
    let scope = workspace.scope().await?;
    let list = || TemplateOperation::List {
        after: String::new(),
    };
    let compiler = ArchiveCompiler::default();
    let expected_id = plugin_template_id(TENANT, "example-plugin", "basic");
    let version = "9".repeat(64);

    let result = workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            list(),
        )
        .await?;
    assert_eq!(result, json!({"items":[]}));
    assert_eq!(
        compiler.take_calls()?,
        [
            format!("put/{expected_id}"),
            format!("publish/{expected_id}/{version}"),
            "list/".into(),
        ]
    );

    let unexpected = ArchiveCompiler {
        returned_template_id: Some("8".repeat(32)),
        ..ArchiveCompiler::default()
    };
    assert!(
        workspace
            .service
            .compiler_templates_execution(
                &scope,
                "compiler-delegation",
                &unexpected,
                list()
            )
            .await
            .is_err_and(|error| error.to_string() ==
                "Compiler returned a different plugin template")
    );
    assert_eq!(unexpected.take_calls()?, [format!("put/{expected_id}")]);

    workspace
        .auth
        .denied_permissions
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization poisoned"))?
        .push(Permission::Use);
    workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            list(),
        )
        .await?;
    assert_eq!(compiler.take_calls()?, ["list/"]);
    Ok(())
}

#[tokio::test]
async fn plugin_administration_stays_outside_specialized_workspaces()
-> Result<()> {
    let workspace = Workspace::start_with_agent(
        json!({"executionContext":"private-case"}),
        Arc::new(InstalledTemplates),
    )
    .await?;
    let scope = workspace.scope().await?;
    let compiler = ArchiveCompiler::default();
    assert!(workspace.service.compiler_templates_execution(&scope, "compiler-delegation", &compiler, TemplateOperation::PluginCatalog).await.is_err_and(|error| error.to_string() == "Template administration is unavailable inside specialized chats"));
    assert!(compiler.take_calls()?.is_empty());
    assert!(
        workspace
            .relationships
            .0
            .lock()
            .map_err(|_| anyhow::anyhow!("template relationships poisoned"))?
            .is_empty()
    );
    Ok(())
}

#[tokio::test]
async fn plugin_catalog_and_enable_follow_tenant_permission() -> Result<()> {
    let workspace = Workspace::start_with_agent(
        json!({"contextMode":"personal"}),
        Arc::new(InstalledTemplates),
    )
    .await?;
    let scope = workspace.scope().await?;
    let compiler = ArchiveCompiler::default();
    let catalog = workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            TemplateOperation::PluginCatalog,
        )
        .await?;
    assert_eq!(
        catalog
            .pointer("/items/0/plugin_id")
            .and_then(Value::as_str),
        Some("example-plugin")
    );
    assert_eq!(
        catalog.pointer("/items/0/enabled").and_then(Value::as_bool),
        Some(true)
    );

    let request = || TemplateOperation::EnablePlugin {
        plugin_id: "example-plugin".into(),
        enabled: true,
    };
    let enabled = workspace
        .service
        .compiler_templates_execution(
            &scope,
            "compiler-delegation",
            &compiler,
            request(),
        )
        .await?;
    assert_eq!(enabled, json!({"enabled":true}));
    workspace
        .auth
        .denied_permissions
        .lock()
        .map_err(|_| anyhow::anyhow!("test authorization poisoned"))?
        .push(Permission::Manage);
    assert!(
        workspace
            .service
            .compiler_templates_execution(
                &scope,
                "compiler-delegation",
                &compiler,
                request()
            )
            .await
            .is_err_and(
                |error| error.to_string() == "Plugin administration denied"
            )
    );

    let relationships = workspace
        .relationships
        .0
        .lock()
        .map_err(|_| anyhow::anyhow!("template relationships poisoned"))?;
    let relations: Vec<_> = relationships
        .iter()
        .map(|edge| edge.relation.as_str())
        .collect();
    assert_eq!(relations, ["parent", "enabled"]);
    assert!(compiler.take_calls()?.is_empty());
    Ok(())
}

#[tokio::test]
async fn terminal_replay_rechecks_present_documents_even_at_the_final_cursor()
-> Result<()> {
    let mut workspace = Workspace::start().await?;
    let context = QueryContext::default();
    let actor = Principal {
        tenant: TENANT,
        user: ACTOR,
        context: &context,
    };
    let input = SendInput::parse(json!({
        "idempotencyKey":"12345678-1234-1234-1234-123456789abc",
        "prompt":"Summarize the document",
        "modelAlias":"local",
        "temporary":false,
    }))?;
    let reservation = workspace
        .store
        .reserve(TENANT, ACTOR, &input, &"f".repeat(64))
        .await?;
    let id = &reservation.generation.id;
    let record = Record {
        id: "b".repeat(32),
        owner_id: ACTOR.into(),
        project_id: None,
        expires_at: Some(now() + 600_000),
        revision: 1,
        updated_at: now(),
        data: json!({
            "status":"ready", "originalName":"example.txt", "size":20,
            "mime":"text/plain", "uploadPolicy":"contract"
        }),
    };
    let mut file = workspace
        .store
        .save(TENANT, Collection::File, &record, false, None)
        .await?;
    workspace
        .store
        .record_evidence(
            TENANT,
            id,
            false,
            &[EvidenceSource {
                resource_type: "pengolo_file".into(),
                resource_id: file.id.clone(),
                manage: false,
                entity_id: None,
                modality: None,
                state_type: None,
            }],
        )
        .await?;
    for (sequence, kind, content) in
        [(1, "content", "protected summary"), (2, "completed", "")]
    {
        workspace
            .store
            .append(
                TENANT,
                id,
                false,
                &OutputEvent {
                    sequence,
                    kind: kind.into(),
                    content: content.into(),
                },
            )
            .await?;
    }
    let initial = workspace.service.events(&actor, id, 2, false).await?;
    assert_eq!(
        initial.pointer("/message/text"),
        Some(&json!("protected summary"))
    );
    assert_eq!(initial.get("events"), Some(&json!([])));

    let authority = workspace.service.uploads.take();
    assert!(
        workspace
            .service
            .events(&actor, id, 2, false)
            .await
            .is_err()
    );
    workspace.service.uploads = authority;

    *file.data.get_mut("uploadPolicy").context("missing pin")? =
        json!("retired-generation");
    workspace
        .store
        .save(TENANT, Collection::File, &file, false, Some(file.revision))
        .await?;
    for cursor in [0, 1, 2] {
        let rejected =
            workspace.service.events(&actor, id, cursor, false).await;
        assert!(
            rejected
                .is_err_and(|e| e.to_string() == "Document contract changed")
        );
    }
    workspace
        .store
        .remove(TENANT, Collection::File, &file.id, false)
        .await?;
    let retained = workspace.service.events(&actor, id, 2, false).await?;
    assert_eq!(
        retained.pointer("/message/text"),
        Some(&json!("protected summary"))
    );
    Ok(())
}
