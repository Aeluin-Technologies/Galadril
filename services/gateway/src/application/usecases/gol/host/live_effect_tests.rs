//! Exercise the effect authority with an immutable Registry publication.

#[path = "../../../../../../../platform/registry/tests/support/memory.rs"]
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

use super::super::{Backend, RuntimeProfile};
use super::*;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, identity,
};
use crate::application::usecases::iam_admin::tests::MemoryIamStore;

const TENANT: &str = "tenant_a";
const USER: &str = "reader";
const PACKAGE: &str = "fixture.contract";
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

struct MetadataPublisher;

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
                ontology == PACKAGE &&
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
) -> Result<Registry<memory::MemoryStore>> {
    Ok(Registry::new(memory::MemoryStore::default()).with_gol(
        GolPublicationConfig::new(
            storage.client.clone(),
            BUCKET,
            authority,
            galadril_registry::gol::registered_external_types()?,
            Arc::new(MetadataPublisher),
        )?,
    ))
}

async fn publish(
    registry: &Registry<memory::MemoryStore>,
    previous: Option<&GolPublication>,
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
    let source = registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: TENANT,
            ontology_id: PACKAGE,
            display_name: PACKAGE,
            files: vec![GolFile {
                path: "contract.gol".into(),
                text: source,
            }],
            author: USER,
            expected_revision: previous
                .map(|publication| publication.source_revision.as_str()),
            origin: None,
        })
        .await?;
    let revision = &source.summary.source_revision;
    let preview = registry
        .preview_gol_dependencies(TENANT, PACKAGE, revision, &[])
        .await?;
    let approval = GolCompileApproval {
        plan_pin: preview
            .plan_pin
            .context("Missing fixture dependency plan")?,
        approved_owners: Vec::new(),
    };
    registry
        .publish_gol_ontology(
            TENANT,
            PACKAGE,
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
            "../../../../../../../schemas/spicedb/schema.zed"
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
) -> Result<(String, Arc<Worker>)> {
    let now = Instant::now();
    let admission = service.admissions.admit(
        actor,
        VerifiedInput {
            source_object_id: SOURCE.into(),
            revision: "fixture_etag".into(),
            flow: Flow::new(Classification::Public),
        },
        now,
    )?;
    let worker = Arc::new(Worker {
        admission: service
            .admissions
            .resolve(&admission, TENANT, SOURCE, now)?
            .context("Missing fixture admission")?,
        gate: Arc::new(AsyncMutex::new(())),
        invalid: Arc::new(AtomicBool::new(false)),
        effects: Mutex::new(EffectHistory::Pristine),
        facts: QueryContext {
            region: Some("europe".into()),
            ..Default::default()
        },
        leases: Mutex::new(BTreeMap::from([(CONTEXT.into(), lease)])),
        dependencies: Mutex::new(BTreeSet::new()),
        pins: Mutex::new(BTreeMap::new()),
        source_marker: [53; 32],
        resume: None,
        sealed: Mutex::new(None),
        expires: now
            .checked_add(Duration::from_secs(30))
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

#[tokio::test]
async fn registry_published_transfer_uses_live_spicedb_and_issues_a_single_use_handoff()
-> Result<()> {
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let registry = publication_registry(&storage, authority.clone())?;
    let publication = publish(&registry, None).await?;
    assert!(
        !storage
            .client
            .list_objects_v2()
            .bucket(BUCKET)
            .send()
            .await?
            .contents()
            .is_empty()
    );

    let service = GolService {
        registry: galadril_registry::grpc::registry_client(
            "http://127.0.0.1:9",
        )?,
        identity: identity(true),
        iam: Arc::new(MemoryIamStore::default()),
        auth: TestAuthorization::new(AuthorizationDecision::Allow),
        admissions: super::super::admission::AdmissionRegistry::new(
            8,
            Duration::from_secs(60),
        )?,
        workers: Workers::new()?,
        backend: Some(Backend {
            provider: super::super::spicedb::SpiceDb::connect(
                &endpoint, "test_key", &authority,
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
            },
            client: storage.client.clone(),
            bucket: BUCKET.into(),
            raw_bucket: BUCKET.into(),
            worker_key: None,
            handoff_issuer_key: None,
            signer: Some(ReceiptSigner::new(&KEY)?),
            stores: RwLock::new(BTreeMap::new()),
        }),
    };
    let backend = service.backend()?;
    let generation = publication.generation.clone();
    let archive = backend.open(TENANT, PACKAGE, Some(&generation)).await?;
    let replacement = publish(&registry, Some(&publication)).await?;
    let current = backend.open(TENANT, PACKAGE, None).await?;
    assert_eq!(current.generation().to_string(), replacement.generation);
    assert_ne!(archive.generation(), current.generation());
    let target = format!("{PACKAGE}::Record");
    let lease = Arc::new(Lease {
        pipeline: PIPELINE.into(),
        revision: REVISION.into(),
        block: BLOCK.into(),
        binding_pipeline: PIPELINE.into(),
        ontology: PACKAGE.into(),
        source_revision: publication.source_revision,
        archive,
        targets: BTreeSet::from([target.clone()]),
        execution_metadata_opened: AtomicBool::new(false),
    });
    let (admission, worker) = open_fixture_worker(
        &service,
        Actor {
            issuer: backend.profile.issuer.clone().into(),
            tenant: TENANT.into(),
            subject_type: "user".into(),
            subject_id: USER.into(),
            cedar: cedar_policy::EntityUid::from_type_name_and_id(
                backend.authority.cedar_principal.parse()?,
                cedar_policy::EntityId::new(USER),
            ),
            clearance: Clearance::new(Classification::Restricted),
        },
        Arc::clone(&lease),
    )?;
    let mut batch = EffectBatch {
        worker: &worker,
        lease: &lease,
        actor: &worker.admission.actor,
        current,
        archives: BTreeMap::new(),
        rechecked: BTreeSet::new(),
    };
    let command = Uuid::from_u128(42);
    let effects: Vec<RequestedEffect> = serde_json::from_value(json!([{
        "operation": "transfer", "target": target,
        "destination": "kafka", "purpose": "pipeline_dispatch",
        "handoff": { "blockId": BLOCK, "commandId": command },
    }]))?;
    let boundary = service.worker_boundary(&worker).await?;
    let mut phase = "fixture";
    let denied = service
        .authorize_effects(
            &effects,
            &mut batch,
            &mut phase,
            &backend.provider.live(),
        )
        .await;
    let Err(denial) = denied else {
        anyhow::bail!("Transfer without source authority was accepted");
    };
    ensure!(
        denial.downcast_ref::<RuntimeError>() == Some(&RuntimeError::Denied),
        "Unexpected fixture denial at {phase}: {denial:#}"
    );
    let raw = authorization_object_id(
        SOURCE
            .strip_prefix("raw:")
            .context("Missing fixture raw scope")?,
    );
    engine
        .register_relation("raw", raw.as_ref(), "owner", "user", USER)
        .await?;

    let receipts = service
        .authorize_effects(
            &effects,
            &mut batch,
            &mut phase,
            &backend.provider.live(),
        )
        .await
        .with_context(|| {
            format!("Fixture authorization stopped at {phase}")
        })?;
    let [Some(handoff)] = receipts.as_slice() else {
        anyhow::bail!("Expected a signed handoff");
    };
    backend
        .signer
        .as_ref()
        .context("Missing fixture signer")?
        .verify_lineage(handoff, TENANT, SOURCE, PIPELINE, REVISION)?
        .verify_command(BLOCK, command)?;

    let completion = service.workers.permits.begin(
        TENANT,
        CONTEXT,
        Arc::clone(&worker.invalid),
        boundary,
        Instant::now(),
        None,
    )?;
    let complete = || {
        serde_json::from_value(json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": REVISION,
            "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": admission,
            "contextId": CONTEXT, "generationId": generation,
            "completion": completion, "succeeded": false,
        }))
    };
    assert!(worker.gate.try_lock().is_err());
    let closed = service
        .runtime_effect(complete()?, EffectAuthority::Worker)
        .await?;
    assert!(closed.allowed);
    assert!(worker.invalid.load(Ordering::Acquire));
    assert!(worker.gate.try_lock().is_ok());
    assert!(matches!(
        service
            .runtime_effect(complete()?, EffectAuthority::Worker)
            .await,
        Err(RuntimeError::Denied)
    ));

    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}
