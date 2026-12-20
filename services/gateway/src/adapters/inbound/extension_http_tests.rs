//! Exercises extension HTTP and JSON contracts through controlled application
//! ports.

use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail, ensure};
use axum::Router;
use axum::extract::State;
use axum::routing::post;
use tokio::net::TcpListener;
use tokio::task::JoinHandle;

use super::*;
use crate::adapters::outbound::extension::ExtensionClient;
use crate::application::ports::pipeline_store::{
    NewPipelineRevision, PipelineDefinition, PipelineStore,
};
use crate::application::ports::upload_store::{
    UploadAdmission, UploadFinalization, UploadStore,
};
use crate::application::ports::user_directory::{UserDirectory, UserStatus};
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, audit,
};
use crate::application::usecases::executable_capabilities::{
    AvailableExecutableVersions, ExecutableCapability,
    ExecutableCapabilityAuthority, ExecutableClass, SourceReleaseContract,
};

const RESOURCE: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const PUBLISHED: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
const REPLACEMENT: &str = "cccccccccccccccccccccccccccccccc";
const BRIDGE_KEY: &str = "fixture-key-with-at-least-32-bytes";
const AUTHORIZE: &str = "/internal/extensions/v1/authorize";
const INGEST: &str = "/internal/extensions/v1/ingestion";

#[derive(Default)]
struct Registry {
    unmanaged_source: AtomicBool,
    replace_on_read: AtomicBool,
    replaced: AtomicBool,
    fail_listing: AtomicUsize,
    fail_revisions: AtomicBool,
    listings: AtomicUsize,
    revision_reads: AtomicUsize,
}

#[async_trait::async_trait]
impl ExecutableCapabilityAuthority for Registry {
    async fn available_versions(
        &self,
        tenant: &str,
    ) -> Result<AvailableExecutableVersions> {
        ensure!(tenant == "tenant_a");
        Ok(["fixture.observe", "fixture.send"]
            .into_iter()
            .map(|id| {
                (id.to_owned(), [Some("1".to_owned())].into_iter().collect())
            })
            .collect())
    }

    async fn classify(
        &self,
        tenant: &str,
        reference: ExecutableCapability<'_>,
    ) -> Result<ExecutableClass> {
        ensure!(
            tenant == "tenant_a" &&
                reference.id == "fixture.observe" &&
                reference.version == Some("1")
        );
        if self.unmanaged_source.load(Ordering::SeqCst) {
            return Ok(ExecutableClass::Unmanaged);
        }
        Ok(ExecutableClass::ApprovedSource {
            binding: SourceReleaseContract {
                schema_path: "schemas/avro/text.avsc".into(),
                parser: "text".into(),
                source_kind: "text".into(),
            },
            activation_revision: uuid::Uuid::new_v4(),
        })
    }
}

impl Registry {
    fn definition(pipeline: &str, revision: &str) -> PipelineDefinition {
        PipelineDefinition {
            authoring: Default::default(),
            previous_revision_id: None,
            pipeline_id: pipeline.into(),
            name: "Mail".into(),
            owner_id: "owner".into(),
            head_revision_id: REPLACEMENT.into(),
            published_revision_id: Some(revision.into()),
            definition: json!({
                "sources": [{"capability_id":"fixture.observe","capability_version":"1","resource_id":RESOURCE}],
                "pipeline": [{
                    "capability_id": "fixture.send",
                    "capability_version": "1",
                    "params": {"resource_id": "source", "mode": "draft"},
                }],
            }),
            author_id: "owner".into(),
            message: String::new(),
            created_at_ms: 0,
            updated_at_ms: 0,
            deleted_at_ms: None,
        }
    }

    fn current_revision(&self) -> &'static str {
        if self.replaced.load(Ordering::SeqCst) {
            REPLACEMENT
        } else {
            PUBLISHED
        }
    }
}

#[async_trait::async_trait]
impl PipelineStore for Registry {
    async fn create(
        &self,
        _: &str,
        _: &NewPipelineRevision<'_>,
    ) -> Result<PipelineDefinition> {
        bail!("A callback cannot create a pipeline")
    }

    async fn update(
        &self,
        _: &str,
        _: &str,
        _: &NewPipelineRevision<'_>,
    ) -> Result<PipelineDefinition> {
        bail!("A callback cannot update a pipeline")
    }

    async fn list(
        &self,
        tenant: &str,
        limit: usize,
    ) -> Result<Vec<PipelineDefinition>> {
        ensure!(tenant == "tenant_a" && limit == 100);
        let listing = self.listings.fetch_add(1, Ordering::SeqCst) + 1;
        ensure!(
            listing != self.fail_listing.load(Ordering::SeqCst),
            "fixture Registry listing failure"
        );
        let revision = self.current_revision();
        Ok(["mail", "followup"]
            .into_iter()
            .map(|pipeline| Self::definition(pipeline, revision))
            .collect())
    }

    async fn get(
        &self,
        tenant: &str,
        pipeline: &str,
    ) -> Result<Option<PipelineDefinition>> {
        ensure!(tenant == "tenant_a" && pipeline == "mail");
        Ok(Some(Self::definition(pipeline, self.current_revision())))
    }

    async fn get_revision(
        &self,
        tenant: &str,
        pipeline: &str,
        revision: &str,
    ) -> Result<Option<PipelineDefinition>> {
        ensure!(
            tenant == "tenant_a" && matches!(pipeline, "mail" | "followup")
        );
        ensure!(matches!(revision, PUBLISHED | REPLACEMENT));
        self.revision_reads.fetch_add(1, Ordering::SeqCst);
        ensure!(
            !self.fail_revisions.load(Ordering::SeqCst),
            "fixture Registry revision failure"
        );
        if self.replace_on_read.load(Ordering::SeqCst) {
            self.replaced.store(true, Ordering::SeqCst);
        }
        Ok(Some(Self::definition(pipeline, revision)))
    }

    async fn publish(
        &self,
        _: &str,
        _: &str,
        _: &str,
    ) -> Result<PipelineDefinition> {
        bail!("A callback cannot publish a pipeline")
    }

    async fn delete(&self, _: &str, _: &str, _: &str) -> Result<()> {
        bail!("A callback cannot delete a pipeline")
    }
}

struct Directory;

#[async_trait::async_trait]
impl UserDirectory for Directory {
    async fn get_user_status(
        &self,
        tenant: &str,
        user: &str,
    ) -> Result<UserStatus> {
        Ok(match (tenant, user) {
            ("tenant_a", "owner") | ("tenant_b", "neighbor") => {
                UserStatus::Active
            },
            ("tenant_a", "suspended") => UserStatus::Disabled,
            _ => UserStatus::NotFound,
        })
    }
}

#[derive(Default)]
struct Storage {
    heads: AtomicUsize,
    signed: AtomicUsize,
    completed: Mutex<Vec<String>>,
}

#[async_trait::async_trait]
impl UploadStore for Storage {
    async fn stage_control(&self, _: &str, _: String) -> Result<()> {
        bail!("Unexpected inline control")
    }

    async fn staging_revision(&self, _: &str) -> Result<String> {
        self.heads.fetch_add(1, Ordering::SeqCst);
        Ok("fixture-etag".into())
    }

    async fn presign_upload(
        &self,
        key: &str,
        expires_in: Duration,
        _: &crate::domain::upload::Declaration,
        audience: crate::application::ports::upload_store::UploadAudience,
    ) -> Result<(String, std::collections::BTreeMap<String, String>)> {
        ensure!(audience == crate::application::ports::upload_store::UploadAudience::Extension);
        ensure!(expires_in == Duration::from_secs(900));
        ensure!(key.starts_with("tenant_a/owner/samples/"));
        self.signed.fetch_add(1, Ordering::SeqCst);
        Ok((
            "https://uploads.invalid/staging".into(),
            std::collections::BTreeMap::new(),
        ))
    }

    async fn promoted(
        &self,
        _: &crate::domain::upload::Session,
    ) -> Result<Option<String>> {
        Ok(Some("final".into()))
    }

    async fn inspect(&self, _: &crate::domain::upload::Session) -> Result<()> {
        Ok(())
    }

    async fn discard(&self, _: &str) -> Result<()> {
        Ok(())
    }

    async fn finalize_upload(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String> {
        ensure!(request.tenant_id == "tenant_a" && request.user_id == "owner");
        ensure!(request.authn_issuer == "service:fixture");
        ensure!(
            request.staging_revision == "fixture-etag" &&
                request.gol_admission == "fixture-receipt"
        );
        self.completed
            .lock()
            .map_err(|_| anyhow!("fixture storage lock"))?
            .push(request.destination_key.into());
        Ok(request.destination_key.into())
    }
}

struct Admission;

#[async_trait::async_trait]
impl UploadAdmission for Admission {
    fn validate_scenario_replay(&self, _: &str) -> Result<()> {
        bail!("Unexpected scenario admission")
    }

    async fn authorize_dispatch(
        &self,
        _: &crate::domain::upload::Session,
        _: &QueryContext,
    ) -> Result<bool> {
        bail!("Unexpected dispatch")
    }

    async fn issue_ingress(
        &self,
        session: &crate::domain::upload::Session,
        context: &QueryContext,
    ) -> Result<String> {
        let tenant = session.tenant.as_str();
        let user = session.owner.as_str();
        let group = session.group.as_str();
        let object_id = session.object.as_str();
        let revision = session.staging_etag.as_str();
        ensure!(tenant == "tenant_a" && user == "owner" && group == "samples");
        ensure!(
            object_id.starts_with("tenant_a/raw/samples/") &&
                object_id.ends_with("/record.dat")
        );
        ensure!(revision == "fixture-etag" && !context.request_id.is_empty());
        Ok("fixture-receipt".into())
    }
}

struct Fixture {
    bridges: ExtensionServices,
    identity: Arc<IdentityService>,
    authorization: Arc<TestAuthorization>,
    registry: Arc<Registry>,
    storage: Arc<Storage>,
    pipelines: PipelineService,
    uploads: UploadService,
}

impl Fixture {
    fn new() -> Result<Self> {
        let identity = Arc::new(IdentityService::new(Arc::new(Directory)));
        let authorization =
            TestAuthorization::new(AuthorizationDecision::Allow);
        let registry = Arc::new(Registry::default());
        let storage = Arc::new(Storage::default());
        let (audit, _) = audit();
        let catalog = serde_json::from_value(json!({
            "schema_version": 1,
            "capabilities": [{
                "id": "fixture.observe", "plugin_version": "1", "kind": "input",
                "targets": ["pipeline"], "name": "Mail", "description": "Fixture resource",
                "parameters_schema": {"x-galadril-resource-binding": {
                    "version": 1, "resource": "resource",
                    "operation": {"kind":"select", "parameter":"resource_id"}
                }}
            }, {
                "id": "fixture.send", "plugin_version": "1", "kind": "output",
                "targets": ["pipeline"], "name": "Send", "description": "Fixture action",
                "parameters_schema": {"x-galadril-resource-binding": {
                    "version": 1, "resource": "resource",
                    "operation": {"kind":"execute", "parameter":"resource_id", "mode":"mode"}
                }}
            }]
        }))?;
        let pipelines = PipelineService::with_catalog(
            std::sync::Arc::clone(&registry) as _,
            std::sync::Arc::clone(&identity),
            std::sync::Arc::clone(&authorization) as _,
            std::sync::Arc::clone(&audit),
            Some(Arc::new(catalog)),
        )
        .with_executable_catalog(std::sync::Arc::clone(&registry) as _);
        let uploads = UploadService::new(
            std::sync::Arc::clone(&storage) as _,
            std::sync::Arc::clone(&identity),
            std::sync::Arc::clone(&authorization) as _,
            audit,
            Arc::new(Admission),
        Arc::new(crate::application::ports::upload_journal::fixture::Journal::default()),
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
        );
        Ok(Self {
            bridges: ExtensionServices::new(vec![Arc::new(
                ExtensionClient::fixture_for(
                    "http://127.0.0.1",
                    secrecy::SecretString::from(BRIDGE_KEY.to_owned()),
                    r#"{"tenant":"tenant_a","user":"owner"}"#,
                )?,
            )])?,
            identity,
            authorization,
            registry,
            storage,
            pipelines,
            uploads,
        })
    }

    fn authority(&self) -> CallbackAuthority<'_> {
        CallbackAuthority {
            bridges: &self.bridges,
            identity: &self.identity,
            authorization: self.authorization.as_ref(),
        }
    }

    fn router(self: &Arc<Self>) -> Router {
        Router::new()
            .route(
                AUTHORIZE,
                post(
                    |State(fixture): State<Arc<Self>>,
                     headers: HeaderMap,
                     Json(actor): Json<CallbackActor>| async move {
                        authorize_request(
                            fixture.authority(),
                            &fixture.pipelines,
                            &headers,
                            &actor,
                        )
                        .await
                    },
                ),
            )
            .route(
                INGEST,
                post(
                    |State(fixture): State<Arc<Self>>,
                     headers: HeaderMap,
                     Json(input): Json<IngestionRequest>| async move {
                        ingest_request(
                            fixture.authority(),
                            &fixture.pipelines,
                            &fixture.uploads,
                            &headers,
                            &input,
                        )
                        .await
                    },
                ),
            )
            .with_state(std::sync::Arc::clone(self))
    }

    fn set_denied(&self, permissions: Vec<Permission>) -> Result<()> {
        *self
            .authorization
            .denied_permissions
            .lock()
            .map_err(|_| anyhow!("fixture authorization lock"))? = permissions;
        Ok(())
    }
}

struct Http {
    client: reqwest::Client,
    origin: String,
    server: JoinHandle<std::io::Result<()>>,
}

impl Http {
    async fn new(fixture: &Arc<Fixture>) -> Result<Self> {
        let client = reqwest::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(5))
            .build()?;
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let origin = format!("http://{}", listener.local_addr()?);
        let router = fixture.router();
        let server =
            tokio::spawn(async move { axum::serve(listener, router).await });
        Ok(Self {
            client,
            origin,
            server,
        })
    }

    async fn post(
        &self,
        route: &str,
        key: Option<&str>,
        body: Value,
    ) -> Result<reqwest::Response> {
        let mut request = self
            .client
            .post(format!("{}{route}", self.origin))
            .json(&body);
        if let Some(key) = key {
            request = request.header("x-extension-key", key);
        }
        Ok(request.send().await?)
    }

    async fn authorized(&self, route: &str, body: Value) -> Result<Value> {
        Ok(self
            .post(route, Some(BRIDGE_KEY), body)
            .await?
            .error_for_status()?
            .json()
            .await?)
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        self.server.abort();
    }
}

#[tokio::test]
async fn resource_callback_returns_read_bindings_from_current_publications()
-> Result<()> {
    let fixture = Arc::new(Fixture::new()?);
    let http = Http::new(&fixture).await?;
    let body =
        json!({"tenant":"tenant_a", "user":"owner", "resource_id":RESOURCE});
    let initial = http.authorized(AUTHORIZE, body.clone()).await?;
    let expected = ["mail", "followup"].map(|pipeline_id| {
        json!({
            "pipeline_id": pipeline_id,
            "revision_id": PUBLISHED,
        })
    });
    assert_eq!(initial, json!({"active":true,"pipelines":expected}));
    assert_eq!(fixture.registry.listings.load(Ordering::SeqCst), 2);
    let other_resource = json!({
        "tenant": "tenant_a", "user": "owner",
        "resource_id": "dddddddddddddddddddddddddddddddd",
    });
    assert_eq!(
        http.authorized(AUTHORIZE, other_resource).await?,
        json!({"active":true,"pipelines":[]})
    );
    assert_eq!(fixture.registry.listings.load(Ordering::SeqCst), 3);

    fixture
        .registry
        .replace_on_read
        .store(true, Ordering::SeqCst);
    assert_eq!(
        http.authorized(AUTHORIZE, body).await?,
        json!({"active":true,"pipelines":[]})
    );
    assert_eq!(fixture.registry.revision_reads.load(Ordering::SeqCst), 6);
    assert_eq!(fixture.registry.listings.load(Ordering::SeqCst), 5);
    Ok(())
}

#[tokio::test]
async fn resource_callback_fails_closed_when_registry_cannot_confirm_policy()
-> Result<()> {
    let body =
        json!({"tenant":"tenant_a", "user":"owner", "resource_id":RESOURCE});
    for (listing, revision_failure, history_reads, message) in [
        (1, false, 0, "Extension pipelines unavailable"),
        (0, true, 1, "Extension pipeline unavailable"),
        (2, false, 2, "Extension pipelines unavailable"),
    ] {
        let fixture = Arc::new(Fixture::new()?);
        fixture
            .registry
            .fail_listing
            .store(listing, Ordering::SeqCst);
        fixture
            .registry
            .fail_revisions
            .store(revision_failure, Ordering::SeqCst);
        let http = Http::new(&fixture).await?;

        let refused =
            http.post(AUTHORIZE, Some(BRIDGE_KEY), body.clone()).await?;
        assert_eq!(refused.status(), StatusCode::SERVICE_UNAVAILABLE);
        assert_eq!(refused.text().await?, message);
        assert_eq!(
            fixture.registry.revision_reads.load(Ordering::SeqCst),
            history_reads
        );
    }
    Ok(())
}

#[tokio::test]
async fn callbacks_reject_unmanaged_source_even_when_present_in_the_runtime_catalog()
-> Result<()> {
    let fixture = Arc::new(Fixture::new()?);
    fixture
        .registry
        .unmanaged_source
        .store(true, Ordering::SeqCst);
    let http = Http::new(&fixture).await?;
    for (route, payload) in [
        (
            AUTHORIZE,
            json!({"tenant":"tenant_a","user":"owner","resource_id":RESOURCE}),
        ),
        (
            INGEST,
            json!({"tenant":"tenant_a","user":"owner","group":"samples","operation":"stage","declaration":crate::domain::upload::Declaration::fixture("record.dat")}),
        ),
    ] {
        let response = http.post(route, Some(BRIDGE_KEY), payload).await?;
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        assert_eq!(response.text().await?, "Extension not active");
    }
    assert_eq!(fixture.registry.revision_reads.load(Ordering::SeqCst), 0);
    Ok(())
}

#[tokio::test]
async fn callback_http_requires_the_bridge_and_enforces_tenant_permissions()
-> Result<()> {
    let fixture = Arc::new(Fixture::new()?);
    let http = Http::new(&fixture).await?;
    for (tenant, user, key) in [
        ("tenant_a", "owner", None),
        ("tenant_a", "owner", Some("wrong-key")),
        ("tenant_b", "owner", Some(BRIDGE_KEY)),
        ("tenant_a", "suspended", Some(BRIDGE_KEY)),
    ] {
        let result = http
            .post(
                AUTHORIZE,
                key,
                json!({"tenant":tenant, "user":user, "resource_id":RESOURCE}),
            )
            .await?;
        assert_eq!(result.status(), StatusCode::FORBIDDEN);
        assert_eq!(result.text().await?, "Extension identity unavailable");
    }
    assert_eq!(fixture.registry.revision_reads.load(Ordering::SeqCst), 0);

    let malformed = http
        .post(
            AUTHORIZE,
            Some(BRIDGE_KEY),
            json!({
                "tenant": "tenant_a", "user": "owner", "resource_id": "../bad",
            }),
        )
        .await?;
    assert_eq!(malformed.status(), StatusCode::BAD_REQUEST);
    assert_eq!(malformed.text().await?, "Invalid resource");
    assert_eq!(fixture.registry.listings.load(Ordering::SeqCst), 0);

    for (pipeline, revision) in [("mail", REPLACEMENT), ("missing", PUBLISHED)]
    {
        let unconfirmed = http.post(AUTHORIZE, Some(BRIDGE_KEY), json!({
            "tenant": "tenant_a", "user": "owner", "pipeline_id": pipeline, "revision_id": revision,
        })).await?;
        assert_eq!(unconfirmed.status(), StatusCode::FORBIDDEN);
        assert_eq!(
            unconfirmed.text().await?,
            "Extension pipeline unavailable"
        );
    }

    let pin = json!({"tenant":"tenant_a", "user":"owner", "pipeline_id":"mail", "revision_id":PUBLISHED});
    assert_eq!(
        http.authorized(AUTHORIZE, pin.clone()).await?,
        json!({"active":true})
    );
    fixture.set_denied(vec![Permission::Execute])?;
    let denied = http.post(AUTHORIZE, Some(BRIDGE_KEY), pin).await?;
    assert_eq!(denied.status(), StatusCode::FORBIDDEN);
    assert_eq!(denied.text().await?, "Extension pipeline unavailable");

    assert_eq!(
        http.authorized(
            AUTHORIZE,
            json!({
                "tenant": "tenant_a", "user": "owner", "resource_id": RESOURCE,
            })
        )
        .await?,
        json!({"active":true,"pipelines":[]})
    );
    assert_eq!(fixture.registry.revision_reads.load(Ordering::SeqCst), 0);
    Ok(())
}

fn completion(tenant: &str, user: &str, staging: &str) -> Value {
    json!({"tenant":tenant,"user":user,"group":"samples","operation":"complete","name":"record.dat","staging":staging})
}

#[tokio::test]
async fn ingestion_callback_binds_stage_and_completion_to_the_live_principal()
-> Result<()> {
    let fixture = Arc::new(Fixture::new()?);
    let http = Http::new(&fixture).await?;
    let stage = json!({"tenant":"tenant_a","user":"owner","group":"samples","operation":"stage","declaration":crate::domain::upload::Declaration::fixture("record.dat")});
    let denied = http.post(INGEST, None, stage.clone()).await?;
    assert_eq!(denied.status(), StatusCode::FORBIDDEN);
    assert_eq!(fixture.storage.signed.load(Ordering::SeqCst), 0);
    let signed = http.authorized(INGEST, stage.clone()).await?;
    assert_eq!(
        signed.pointer("/data/requestStagingUpload/stageStatus"),
        Some(&json!("reserved"))
    );
    let staged = signed
        .pointer("/data/requestStagingUpload/stagingKey")
        .and_then(Value::as_str)
        .context("Expected staging key")?;
    let nonce = staged
        .strip_prefix("tenant_a/owner/samples/")
        .context("Expected tenant, owner, and group in staging key")?;
    assert_eq!(
        signed.pointer("/data/requestStagingUpload/uploadUrl"),
        Some(&json!("https://uploads.invalid/staging"))
    );

    let foreign = http
        .post(
            INGEST,
            Some(BRIDGE_KEY),
            completion("tenant_b", "neighbor", staged),
        )
        .await?;
    assert_eq!(foreign.status(), StatusCode::FORBIDDEN);
    assert_eq!(fixture.storage.heads.load(Ordering::SeqCst), 0);

    let complete = completion("tenant_a", "owner", staged);
    fixture.set_denied(vec![Permission::Ingest])?;
    let revoked = http
        .post(INGEST, Some(BRIDGE_KEY), complete.clone())
        .await?;
    assert_eq!(revoked.status(), StatusCode::FORBIDDEN);
    assert_eq!(fixture.storage.heads.load(Ordering::SeqCst), 0);

    let expected_key = format!("tenant_a/raw/samples/{nonce}/record.dat");
    fixture.set_denied(vec![])?;
    assert_eq!(
        http.authorized(INGEST, complete).await?,
        json!({"data":{"completeUpload":expected_key}})
    );
    let replay = http.authorized(INGEST, stage).await?;
    assert_eq!(
        replay.pointer("/data/requestStagingUpload"),
        Some(
            &json!({"stageStatus":"admitted","stagingKey":staged,"uploadUrl":"","headers":[]})
        )
    );
    assert_eq!(fixture.storage.signed.load(Ordering::SeqCst), 1);
    assert_eq!(fixture.storage.heads.load(Ordering::SeqCst), 1);
    assert_eq!(
        *fixture
            .storage
            .completed
            .lock()
            .map_err(|_| anyhow!("fixture storage lock"))?,
        [expected_key]
    );
    Ok(())
}
