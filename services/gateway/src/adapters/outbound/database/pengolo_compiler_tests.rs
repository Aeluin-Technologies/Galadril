//! Compiler authority and publication contracts over the RLS-aware store.

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use testcontainers_modules::testcontainers::{ContainerAsync, ImageExt as _};
use tokio::sync::Notify;

use super::*;
use crate::adapters::outbound::database::connection::Database;
use crate::adapters::outbound::database::iam::PgIamStore;
use crate::adapters::outbound::database::pengolo::PgPengoloStore;
use crate::adapters::outbound::scribe::DisabledScribeAgent;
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
        assert_eq!(file.mime, "application/pdf");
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

    async fn read(&self, _: &str) -> Result<FileChunks> {
        anyhow::bail!("unexpected storage read")
    }

    async fn download_url(&self, _: &str, _: u64) -> Result<String> {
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
            data: json!({"executionContext":"private-case"}),
        };
        store
            .save(TENANT, Collection::Project, &project, false, None)
            .await?;
        let objects = Arc::new(PublicationObjects::default());
        let auth = TestAuthorization::new(AuthorizationDecision::Allow);
        let relationships = Arc::new(TemplateRelationships::default());
        let service = PengoloService::new(
            store.clone(),
            Arc::new(DisabledScribeAgent),
            objects.clone(),
            identity(true),
            auth.clone(),
            Arc::new(PgIamStore::new(database)),
            relationships.clone(),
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
