//! Exercise the effect authority with an immutable Registry publication.

#[path = "../../../../../platform/registry/tests/support/memory.rs"]
mod memory;

use std::sync::RwLock;

use galadril_ontology::Classification;
use galadril_ontology::authorization::Clearance;
use galadril_registry::domain::Registry;
use galadril_registry::gol::{
    GolAuthorityConfig, GolFile, authorization_object_id,
};
use galadril_registry::gol_service::{
    GolCompileApproval, GolPublication, GolPublicationConfig,
    MetadataProvisioner, SaveGolOntology,
};
use loth::engine::{EngineSettings, LothEngine};
use loth::{LothConfig, SchemaMode, TextSource};
use serde_json::json;
use testcontainers_modules::testcontainers::core::{
    IntoContainerPort, WaitFor,
};
use testcontainers_modules::testcontainers::runners::AsyncRunner;
use testcontainers_modules::testcontainers::{
    ContainerAsync, GenericImage, ImageExt,
};

use super::super::{Backend, RelatedResourceBinding, RuntimeProfile};
use super::*;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, identity,
};
use crate::application::usecases::iam_admin::tests::MemoryIamStore;

const TENANT: &str = "tenant_a";
const USER: &str = "reader";
const SAMPLE_PACKAGE: &str = "prism.samples";
const PACKAGE: &str = "fixture.contract";
const MAIL_PACKAGE: &str = "communication.mail";
const MAIL_ATTACHMENT_TARGET: &str = "documents.attachments::Attachment";
const SOURCE: &str = "raw:tenant_a/input";
const BLOCK: &str = "sink";
const PIPELINE: &str = "fixture_pipeline";
const REVISION: &str = "fixture_revision";
const CONTEXT: &str = "fixture_context";
const KEY: [u8; 32] = [17; 32];

const BUCKET: &str = "gol-effect-fixture";

struct RustFs {
    container: ContainerAsync<GenericImage>,
    client: aws_sdk_s3::Client,
}

async fn start_storage() -> Result<RustFs> {
    use aws_sdk_s3::config::{BehaviorVersion, Credentials, Region};

    let container = GenericImage::new(
        "rustfs/rustfs",
        "1.0.1@sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c",
    )
    .with_exposed_port(9000.tcp())
    .with_wait_for(WaitFor::Nothing)
    .with_env_var("RUSTFS_ACCESS_KEY", "gol-test-access")
    .with_env_var("RUSTFS_SECRET_KEY", "gol-test-secret")
    .with_env_var("RUSTFS_CONSOLE_ENABLE", "false")
    .with_cmd(["rustfs", "/data"])
    .start()
    .await?;
    let endpoint = format!(
        "http://{}:{}",
        container.get_host().await?,
        container.get_host_port_ipv4(9000).await?,
    );
    let health = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(1))
        .build()?;
    tokio::time::timeout(Duration::from_secs(35), async {
        loop {
            if health
                .get(format!("{endpoint}/health/ready"))
                .send()
                .await
                .is_ok_and(|response| response.status().is_success())
            {
                break;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    })
    .await
    .context("RustFS fixture readiness timed out")?;
    let client = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version(BehaviorVersion::latest())
            .region(Region::new("us-east-1"))
            .credentials_provider(Credentials::new(
                "gol-test-access",
                "gol-test-secret",
                None,
                None,
                "fixture",
            ))
            .endpoint_url(endpoint)
            .force_path_style(true)
            .build(),
    );
    client.create_bucket().bucket(BUCKET).send().await?;
    Ok(RustFs { container, client })
}

struct MetadataPublisher(&'static str);

#[async_trait::async_trait]
impl MetadataProvisioner for MetadataPublisher {
    async fn provision(
        &self,
        tenant: &str,
        ontology: &str,
        actor: &str,
        symbols: &[galadril_ontology::SymbolRef],
    ) -> Result<()> {
        ensure!(
            tenant == TENANT &&
                ontology == self.0 &&
                actor == USER &&
                !symbols.is_empty(),
            "Unexpected Registry metadata publication"
        );
        Ok(())
    }
}

fn publication_registry(
    storage: &RustFs,
    authority: GolAuthorityConfig,
    package: &'static str,
) -> Result<Registry<memory::MemoryStore>> {
    Ok(Registry::new(memory::MemoryStore::default()).with_gol(
        GolPublicationConfig::new(
            storage.client.clone(),
            BUCKET,
            authority,
            galadril_registry::gol::registered_external_types()?,
            Arc::new(MetadataPublisher(package)),
        )?,
    ))
}

async fn publish(
    registry: &Registry<memory::MemoryStore>,
    previous: Option<&GolPublication>,
    package: &str,
) -> Result<GolPublication> {
    let source = r#"ontology fixture.contract version "1.0.0" {
              entity Record { field title: String; }
              access Record {
                resource: "gol_resource";
                permission read_access { relation: "read"; cedar: "Gol::Action::\"read\""; }
                permission write_access { relation: "write"; cedar: "Gol::Action::\"write\""; }
                permission describe { relation: "describe"; cedar: "Gol::Action::\"describe\""; }
                permission transfer { relation: "transfer"; cedar: "Gol::Action::\"transfer\""; }
                permission execute { relation: "execute"; cedar: "Gol::Action::\"execute\""; }
              }
            }"#;
    let source = if previous.is_some() {
        source.replace("1.0.0", "1.0.1").replace(
            "field title: String;",
            "field title: String; field note: String;",
        )
    } else {
        source.to_owned()
    };
    let source = if package == SAMPLE_PACKAGE {
        include_str!("../../../../../tests/e2e/fixtures/prism/galadril_plugins/prism/samples.gol").to_owned()
    } else if package == MAIL_PACKAGE {
        include_str!(
            "../../../../../plugins/utils/src/galadril_plugins/utils/ontologies/mail.gol"
        )
        .to_owned()
    } else {
        source
    };
    let expected_head = if previous.is_some() {
        Some(registry.tenant(TENANT).await?.head_revision_id)
    } else {
        None
    };
    let source = registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: TENANT,
            ontology_id: package,
            display_name: package,
            files: vec![GolFile {
                path: "contract.gol".into(),
                text: source,
            }],
            author: USER,
            expected_revision: expected_head.as_deref(),
            origin: None,
        })
        .await?;
    let revision = &source.summary.source_revision;
    let preview = registry
        .preview_gol_dependencies(TENANT, package, revision, &[])
        .await?;
    let approval = GolCompileApproval {
        plan_pin: preview
            .plan_pin
            .context("Missing fixture dependency plan")?,
        approved_owners: Vec::new(),
    };
    if package == MAIL_PACKAGE {
        let validation = registry
            .validate_gol_ontology(TENANT, package, revision, &approval)
            .await?;
        ensure!(
            validation.status == "valid",
            "Mail fixture validation diagnostics: {:?}",
            validation
                .diagnostics
                .iter()
                .map(|item| (&item.code, &item.message))
                .collect::<Vec<_>>(),
        );
    }
    registry
        .publish_gol_ontology(
            TENANT,
            package,
            revision,
            previous.map(|publication| publication.generation.as_str()),
            USER,
            &approval,
        )
        .await
}

async fn authority_fixture() -> Result<(
    testcontainers_modules::testcontainers::ContainerAsync<GenericImage>,
    LothEngine,
    String,
)> {
    let container = GenericImage::new("authzed/spicedb", "v1.56.2")
        .with_exposed_port(50051.tcp())
        .with_wait_for(WaitFor::message_on_stderr(
            "grpc server started serving",
        ))
        .with_cmd([
            "serve",
            "--grpc-preshared-key=test_key",
            "--datastore-engine=memory",
            "--telemetry-endpoint=",
            "--skip-release-check",
        ])
        .start()
        .await?;
    let endpoint = format!(
        "http://{}:{}",
        container.get_host().await?,
        container.get_host_port_ipv4(50051).await?,
    );
    let config = LothConfig::new(endpoint.clone(), "test_key")
        .with_zed_schema(TextSource::from_inline(include_str!(
            "../../../../../schemas/spicedb/schema.zed"
        )));
    let (engine, _) = LothEngine::from_config(
        config,
        EngineSettings {
            schema_mode: SchemaMode::ApplyIfDifferent,
            enable_replication_fail_closed: false,
        },
    )
    .await?;

    let ontology =
        authorization_object_id(&format!("{TENANT}/{PACKAGE}")).into_owned();
    let raw = authorization_object_id(
        SOURCE
            .strip_prefix("raw:")
            .context("Missing fixture raw scope")?,
    );
    for (resource, id, relation, subject, value) in [
        ("tenant", TENANT, "member", "user", USER),
        ("ontology", ontology.as_str(), "parent", "tenant", TENANT),
        ("ontology", ontology.as_str(), "owner", "user", USER),
        ("raw", raw.as_ref(), "parent", "tenant", TENANT),
    ] {
        engine
            .register_relation(resource, id, relation, subject, value)
            .await?;
    }
    Ok((container, engine, endpoint))
}

fn open_fixture_worker(
    service: &GolService,
    actor: Actor,
    lease: Arc<Lease>,
    source_revision: &str,
    marker: &str,
) -> Result<(String, Arc<Worker>)> {
    let now = Instant::now();
    let admission = service.admissions.admit(
        actor,
        VerifiedInput {
            source_object_id: SOURCE.into(),
            revision: source_revision.into(),
            flow: Flow::new(Classification::Public),
        },
        now,
    )?;
    let worker = Arc::new(Worker {
        detached: false,
        ingress_route: None,
        admission: service
            .admissions
            .resolve(&admission, TENANT, SOURCE, now)?
            .context("Missing fixture admission")?,
        gate: Arc::new(AsyncMutex::new(())),
        invalid: Arc::new(AtomicBool::new(false)),
        effects: Mutex::new(EffectHistory::Pristine),
        facts: QueryContext {
            region: Some("europe".into()),
            hour_utc: i64::from(chrono::Timelike::hour(&chrono::Utc::now())),
            ..Default::default()
        },
        leases: Mutex::new(BTreeMap::from([(CONTEXT.into(), lease)])),
        dependencies: Mutex::new(BTreeSet::new()),
        pins: Mutex::new(BTreeMap::new()),
        source_marker: Sha256::digest(marker.as_bytes()).into(),
        resume: None,
        sealed: Mutex::new(None),
        expires: now
            .checked_add(Duration::from_secs(60))
            .context("Fixture clock overflow")?,
    });
    service
        .workers
        .entries
        .lock()
        .map_err(|_| anyhow::anyhow!("Fixture worker registry poisoned"))?
        .insert(admission.clone(), Arc::clone(&worker));
    Ok((admission, worker))
}

async fn journal_raw(
    journal: &dyn UploadJournal,
    key: &str,
    etag: &str,
    marker: &str,
    checksum: String,
) -> Result<()> {
    use crate::domain::upload::{Session, State};
    let mut session = Session::fixture();
    session.tenant = TENANT.into();
    session.owner = USER.into();
    session.object = key.into();
    session.staging = format!("fixture/{key}");
    session.object_etag = etag.into();
    let attached = key.ends_with("-attachment-0");
    session.route.attach_only = attached;
    session.route.pipeline_id = PIPELINE.into();
    session.route.revision_id = REVISION.into();
    session.issuer = "service:utils".into();
    session.state = if attached {
        State::Admitted
    } else {
        State::Published
    };
    session.admission_hash = Sha256::digest(marker.as_bytes()).to_vec();
    session.file.checksum = checksum;
    let facts = QueryContext {
        region: Some("europe".into()),
        ..Default::default()
    };
    session.context_hash =
        crate::application::ports::upload_policy::context_hash(&facts)?;
    journal.reserve(&session, &facts).await?;
    Ok(())
}

async fn live_service(
    storage: &RustFs,
    authority: GolAuthorityConfig,
    endpoint: &str,
    registry_endpoint: &str,
) -> Result<GolService> {
    service_with_storage(
        storage.client.clone(),
        authority,
        endpoint,
        registry_endpoint,
    )
    .await
}

async fn service_with_storage(
    client: aws_sdk_s3::Client,
    authority: GolAuthorityConfig,
    endpoint: &str,
    registry_endpoint: &str,
) -> Result<GolService> {
    Ok(GolService {
        partition_readers: std::sync::OnceLock::new(),
        analytics_causal: std::sync::OnceLock::new(),
        registry: galadril_registry::grpc::registry_client_with_key(
            registry_endpoint,
            &KEY,
        )?,
        identity: identity(true),
        iam: Arc::new(MemoryIamStore::default().with_gol_clearance(
            TENANT,
            USER,
            Clearance::new(Classification::Restricted),
        )),
        auth: TestAuthorization::new(AuthorizationDecision::Allow),
        admissions: super::super::admission::AdmissionRegistry::new(
            8,
            Duration::from_secs(60),
        )?,
        workers: Workers::new()?,
        native_settlements: None,
        backend: Some(Backend {
            compiler: authority.compiler_profile()?,
            provider: super::super::spicedb::SpiceDb::connect(
                endpoint, "test_key", &authority,
            )
            .await?,
            authority,
            profile: RuntimeProfile {
                issuer: "fixture_issuer".into(),
                metadata_destination: "browser".parse()?,
                metadata_purpose: "ontology_exploration".parse()?,
                source_destination: "registry".parse()?,
                source_purpose: "ontology_authoring".parse()?,
                context_floor: Flow::new(Classification::Public),
                shared_state_floor: Flow::new(Classification::Restricted),
                ingress_floors: BTreeMap::new(),
                related_resource_bindings: BTreeMap::new(),
            },
            client,
            bucket: BUCKET.into(),
            raw_bucket: BUCKET.into(),
            worker_key: None,
            handoff_issuer_key: None,
            attachment_receiver_key: None,
            document_receiver_key: None,
            document_transfers: super::super::DocumentTransfers::new(),
            signer: Some(ReceiptSigner::new(&KEY)?),
            stores: RwLock::new(BTreeMap::new()),
        }),
    })
}

struct RunningRegistry {
    registry_endpoint: String,
    shutdown: tokio::sync::oneshot::Sender<()>,
    server: tokio::task::JoinHandle<Result<(), tonic::transport::Error>>,
}

async fn serve_registry(
    registry: Arc<Registry<memory::MemoryStore>>,
) -> Result<RunningRegistry> {
    use galadril_registry::grpc::RegistryGrpc;
    use galadril_registry::proto::registry_server::RegistryServer;

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let registry_endpoint = format!("http://{}", listener.local_addr()?);
    let incoming = futures::stream::unfold(listener, |listener| async move {
        let connection =
            listener.accept().await.map(|(connection, _)| connection);
        Some((connection, listener))
    });
    let (shutdown, stopped) = tokio::sync::oneshot::channel::<()>();
    let server = tokio::spawn(
        tonic::transport::Server::builder()
            .add_service(RegistryServer::new(
                RegistryGrpc::new(registry).with_gateway_key(&KEY)?,
            ))
            .serve_with_incoming_shutdown(incoming, async {
                drop(stopped.await);
            }),
    );
    Ok(RunningRegistry {
        registry_endpoint,
        shutdown,
        server,
    })
}

mod analytics;
mod attachments;
mod models;
mod revocation;
mod source_availability;
mod transfer;
mod worker;
