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

use super::super::{Backend, RelatedResourceBinding, RuntimeProfile};
use super::*;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization, identity,
};
use crate::application::usecases::iam_admin::tests::MemoryIamStore;

const TENANT: &str = "tenant_a";
const USER: &str = "reader";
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
    let source = if package == MAIL_PACKAGE {
        include_str!(
            "../../../../../../../plugins/utils/src/galadril_plugins/utils/mail.gol"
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
        source_marker: Sha256::digest(marker.as_bytes()).into(),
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
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use galadril_registry::domain::PutPipeline;
    use galadril_registry::grpc::{RegistryGrpc, registry_client_with_key};
    use galadril_registry::proto::registry_server::{
        Registry as RegistryRpc, RegistryServer,
    };
    use galadril_registry::proto::{
        ExecutableCapabilityState, SetExecutableCapabilityActivationRequest,
    };
    use galadril_registry::state::GolBindingRecord;

    const CAPABILITY: &str = "fixture.algorithm.approved";
    const VERSION: &str = "1.0.0";
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let approvals = ExecutableCapabilityCatalog::parse(&serde_json::to_vec(
        &json!({"capabilities":[{
            "capability_id": CAPABILITY, "capability_version": VERSION,
            "capability_binding": {"artifact_sha256": "a".repeat(64), "projection_version":1,"input_path":"data","output_key":"proposal"}
        }]}),
    )?)?;
    let registry = Arc::new(
        publication_registry(&storage, authority.clone(), PACKAGE)?
            .with_executable_capability_catalog(approvals),
    );
    let publication = publish(&registry, None, PACKAGE).await?;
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

    let activation_request = |state: ExecutableCapabilityState,
                              expected|
     -> Result<_> {
        let mut request =
            tonic::Request::new(SetExecutableCapabilityActivationRequest {
                tenant_id: TENANT.into(),
                capability_id: CAPABILITY.into(),
                capability_version: VERSION.into(),
                desired_state: state.into(),
                expected_activation_revision: expected,
                actor_id: USER.into(),
                ..SetExecutableCapabilityActivationRequest::default()
            });
        request
            .metadata_mut()
            .insert("x-galadril-registry-key", "11".repeat(32).parse()?);
        Ok(request)
    };
    let authority_service =
        RegistryGrpc::new(Arc::clone(&registry)).with_gateway_key(&KEY)?;
    let activation = authority_service
        .set_executable_capability_activation(activation_request(
            ExecutableCapabilityState::Active,
            None,
        )?)
        .await?
        .into_inner();
    let fixture = registry.put_pipeline(PutPipeline {
        tenant_id: TENANT, pipeline_id: PIPELINE, name: "Fixture", owner_id: USER,
        definition: json!({"name":"Fixture","sources":[{"id":"source"}],"pipeline":[{
            "step":BLOCK,"type":"algorithm","input_from":["source"],
            "capability_id":CAPABILITY,"capability_version":VERSION
        }]}),
        author: USER, message: "Pin deployment", expected_revision_id: None, create_only: true,
    }).await?;
    let target = format!("{PACKAGE}::Record");
    let (_, revision) = registry
        .put_binding(
            TENANT,
            &fixture.head_revision_id,
            GolBindingRecord {
                pipeline_id: PIPELINE.into(),
                block_id: BLOCK.into(),
                ontology_id: PACKAGE.into(),
                generation: String::new(),
                source_revision: String::new(),
                symbols: vec![target.clone()],
                updated_at_ms: 0,
            },
        )
        .await?;
    registry
        .publish_pipeline(TENANT, PIPELINE, &revision)
        .await?;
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
                RegistryGrpc::new(Arc::clone(&registry))
                    .with_gateway_key(&KEY)?,
            ))
            .serve_with_incoming_shutdown(incoming, async {
                drop(stopped.await);
            }),
    );
    let raw_key = SOURCE
        .strip_prefix("raw:")
        .context("Missing fixture raw scope")?;
    let marker = "authenticated-fixture-upload";
    let object = storage
        .client
        .put_object()
        .bucket(BUCKET)
        .key(raw_key)
        .metadata("tenant", TENANT)
        .metadata("owner", USER)
        .metadata("authz-origin", "gateway")
        .metadata("authz-gol-admission", marker)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"fixture"))
        .send()
        .await?;
    let source_revision =
        object.e_tag().context("missing fixture object revision")?;

    let service = GolService {
        registry: registry_client_with_key(&registry_endpoint, &KEY)?,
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
                related_resource_bindings: BTreeMap::new(),
            },
            client: storage.client.clone(),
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
    };
    let backend = service.backend()?;
    let generation = publication.generation.clone();
    let archive = backend.open(TENANT, PACKAGE, Some(&generation)).await?;
    let replacement = publish(&registry, Some(&publication), PACKAGE)
        .await
        .context("Publish replacement from current fixture tenant head")?;
    let current = backend.open(TENANT, PACKAGE, None).await?;
    assert_eq!(current.generation().to_string(), replacement.generation);
    assert_ne!(archive.generation(), current.generation());
    let lease = Arc::new(Lease {
        pipeline: PIPELINE.into(),
        revision: revision.clone(),
        block: BLOCK.into(),
        binding_pipeline: PIPELINE.into(),
        binding_block: BLOCK.into(),
        resource_resolver: None,
        ontology: PACKAGE.into(),
        source_revision: publication.source_revision,
        archive,
        targets: BTreeSet::from([target.clone()]),
        execution_metadata_opened: AtomicBool::new(false),
    });
    let mut substituted = service
        .registry
        .clone()
        .get_gol_binding(GetGolBindingRequest {
            tenant_id: TENANT.into(),
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: revision.clone(),
            block_id: BLOCK.into(),
        })
        .await?
        .into_inner();
    assert!(lease.matches_binding(substituted.clone()));
    substituted.resource_resolver =
        Some(galadril_registry::proto::PublishedResourceResolver {
            tenant_id: TENANT.into(),
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: revision.clone(),
            block_id: BLOCK.into(),
            capability_id: "fixture.algorithm.find".into(),
            capability_version: "1.0.0".into(),
            activation_revision: Uuid::new_v4().to_string(),
            publication_sha256: "a".repeat(64),
            release: Some(galadril_registry::proto::ResourceResolverBinding {
                artifact_sha256: "b".repeat(64),
                workload_alias: "fixture-resolver".into(),
                transfer_symbol: target.clone(),
                projection_version: 1,
            }),
        });
    assert!(
        !lease.matches_binding(substituted),
        "A live GOL scope must reject a role substituted after lease creation"
    );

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
        source_revision,
        marker,
    )?;
    let mut batch = EffectBatch {
        worker: &worker,
        lease: &lease,
        actor: &worker.admission.actor,
        current,
        archives: BTreeMap::new(),
        rechecked: BTreeSet::new(),
        source_override: None,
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
        .verify_lineage(handoff, TENANT, SOURCE, PIPELINE, &revision)?
        .verify_command(BLOCK, command)?;

    drop(boundary);
    let begin = || {
        serde_json::from_value(json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": revision,
            "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": admission,
            "contextId": CONTEXT, "generationId": generation,
            "effects": [{"operation":"transfer","target": target,"destination":"kafka","purpose":"pipeline_dispatch"}]
        }))
    };
    let EffectRequest::Begin(request) = begin()? else {
        anyhow::bail!("Missing fixture Begin request");
    };
    let mut phase = "fixture";
    let accepted = service
        .begin_effects(request, &mut phase)
        .await
        .with_context(|| {
            format!("Initial permitted Begin stopped at {phase}")
        })?;
    let completion =
        accepted.permit.context("Missing live transfer permit")?;
    let revoked = authority_service
        .set_executable_capability_activation(activation_request(
            ExecutableCapabilityState::Revoked,
            activation.activation_revision,
        )?)
        .await?
        .into_inner();
    assert!(worker.gate.try_lock().is_err());
    let closed = service.runtime_effect(serde_json::from_value(json!({
        "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": revision,
        "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": admission,
        "contextId": CONTEXT, "generationId": generation,
        "completion": completion, "succeeded": true,
    }))?, EffectAuthority::Worker).await?;
    assert!(closed.allowed);
    assert!(worker.gate.try_lock().is_ok());
    assert!(!worker.invalid.load(Ordering::Acquire));
    ensure!(
        matches!(
            service
                .runtime_effect(begin()?, EffectAuthority::Worker)
                .await,
            Err(RuntimeError::Denied)
        ),
        "Revoked publication admitted a new effect on an existing lease"
    );
    let reactivated = authority_service
        .set_executable_capability_activation(activation_request(
            ExecutableCapabilityState::Active,
            revoked.activation_revision.clone(),
        )?)
        .await?
        .into_inner();
    assert_ne!(reactivated.activation_revision, revoked.activation_revision);
    ensure!(
        matches!(
            service
                .runtime_effect(begin()?, EffectAuthority::Worker)
                .await,
            Err(RuntimeError::Denied)
        ),
        "Reactivating the artifact restored an old publication's authority"
    );
    assert!(
        registry
            .pipeline_revision(TENANT, PIPELINE, &revision)
            .await
            .is_ok()
    );
    drop(shutdown);
    server.await??;
    assert!(matches!(
        service
            .runtime_effect(begin()?, EffectAuthority::Worker)
            .await,
        Err(RuntimeError::Unavailable)
    ));
    assert!(worker.gate.try_lock().is_ok());
    assert!(!worker.invalid.load(Ordering::Acquire));

    let completion = service.workers.permits.begin(
        TENANT,
        CONTEXT,
        Arc::clone(&worker.invalid),
        Arc::clone(&worker.gate).try_lock_owned()?,
        Instant::now(),
        None,
    )?;
    let complete = || {
        serde_json::from_value(json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": revision,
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

#[tokio::test]
async fn related_resource_requires_the_current_raw_owner_and_releases_only_exact_bytes()
-> Result<()> {
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let registry =
        publication_registry(&storage, authority.clone(), MAIL_PACKAGE)?;
    let publication = publish(&registry, None, MAIL_PACKAGE).await?;
    let bytes = b"bounded original attachment";
    let digest = format!("{:x}", Sha256::digest(bytes));
    let basename = format!("email-{}-{}", "a".repeat(32), "b".repeat(32));
    let original =
        format!("{TENANT}/raw/email/{}/{basename}.json", "c".repeat(32));
    let attachment_name = format!("{basename}-attachment-0");
    let attachment =
        format!("{TENANT}/raw/email/{}/{attachment_name}", "d".repeat(32));
    let marker = "authenticated-fixture-upload";
    let envelope = serde_json::to_vec(&json!({"resource_links":{
        "version": 1, "primary_name": format!("{basename}.json"),
        "secondary": [{
            "name": attachment_name, "media_type": "text/plain",
            "key": attachment, "sha256": digest
        }]
    }}))?;

    for (key, media_type, document) in [
        (attachment.as_str(), "text/plain", bytes.to_vec()),
        (original.as_str(), "application/json", envelope),
    ] {
        storage
            .client
            .put_object()
            .bucket(BUCKET)
            .key(key)
            .metadata("tenant", TENANT)
            .metadata("owner", USER)
            .metadata("authz-resource", format!("raw:{key}"))
            .metadata("authz-origin", "gateway")
            .metadata("authz-permission", "ingest")
            .metadata("authz-issuer", "service:utils")
            .metadata("authz-gol-admission", marker)
            .content_type(media_type)
            .body(aws_sdk_s3::primitives::ByteStream::from(document))
            .send()
            .await?;
    }
    let head = storage
        .client
        .head_object()
        .bucket(BUCKET)
        .key(&original)
        .send()
        .await?;
    let original_revision =
        head.e_tag().context("missing trigger etag")?.to_owned();
    let raw = authorization_object_id(&attachment);
    let ontology =
        authorization_object_id(&format!("{TENANT}/{MAIL_PACKAGE}"))
            .into_owned();
    for (resource, id, relation, subject, value) in [
        ("ontology", ontology.as_str(), "parent", "tenant", TENANT),
        ("ontology", ontology.as_str(), "owner", "user", USER),
        ("raw", raw.as_ref(), "parent", "tenant", TENANT),
    ] {
        engine
            .register_relation(resource, id, relation, subject, value)
            .await?;
    }

    let auth = TestAuthorization::new(AuthorizationDecision::Allow);
    let service = GolService {
        registry: galadril_registry::grpc::registry_client(
            "http://127.0.0.1:9",
        )?,
        identity: identity(true),
        iam: Arc::new(MemoryIamStore::default()),
        auth: auth.clone(),
        admissions: super::super::admission::AdmissionRegistry::new(
            8,
            Duration::from_secs(60),
        )?,
        workers: Workers::new()?,
        native_settlements: None,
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
                related_resource_bindings: BTreeMap::from([(
                    format!("{TENANT}/email"),
                    RelatedResourceBinding {
                        issuer: "service:utils".to_owned(),
                        target: MAIL_ATTACHMENT_TARGET.to_owned(),
                    },
                )]),
                ingress_floors: BTreeMap::from([(
                    format!("{TENANT}/email"),
                    Flow::new(Classification::Internal),
                )]),
            },
            client: storage.client.clone(),
            bucket: BUCKET.into(),
            raw_bucket: BUCKET.into(),
            worker_key: None,
            handoff_issuer_key: None,
            attachment_receiver_key: Some(super::super::to_channel_key(
                [43; 32],
            )),
            document_receiver_key: None,
            document_transfers: super::super::DocumentTransfers::new(),
            signer: Some(ReceiptSigner::new(&KEY)?),
            stores: RwLock::new(BTreeMap::new()),
        }),
    };
    let backend = service.backend()?;
    let current = backend.open(TENANT, MAIL_PACKAGE, None).await?;
    let target = MAIL_ATTACHMENT_TARGET.to_owned();
    let lease = Arc::new(Lease {
        pipeline: PIPELINE.into(),
        revision: REVISION.into(),
        block: BLOCK.into(),
        binding_pipeline: PIPELINE.into(),
        binding_block: BLOCK.into(),
        resource_resolver: None,
        ontology: MAIL_PACKAGE.into(),
        source_revision: publication.source_revision,
        archive: backend
            .open(TENANT, MAIL_PACKAGE, Some(&publication.generation))
            .await?,
        targets: BTreeSet::from([target.clone()]),
        execution_metadata_opened: AtomicBool::new(false),
    });
    let original_source = format!("raw:{original}");
    let now = Instant::now();
    let admission = service.admissions.admit(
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
        VerifiedInput {
            source_object_id: original_source.as_str().into(),
            revision: original_revision.as_str().into(),
            flow: Flow::new(Classification::Public),
        },
        now,
    )?;
    let worker = Worker {
        admission: service
            .admissions
            .resolve(&admission, TENANT, &original_source, now)?
            .context("missing mail admission")?,
        gate: Arc::new(AsyncMutex::new(())),
        invalid: Arc::new(AtomicBool::new(false)),
        effects: Mutex::new(EffectHistory::Pristine),
        facts: QueryContext {
            region: Some("europe".into()),
            ..Default::default()
        },
        leases: Mutex::new(BTreeMap::from([(
            CONTEXT.into(),
            Arc::clone(&lease),
        )])),
        dependencies: Mutex::new(BTreeSet::new()),
        pins: Mutex::new(BTreeMap::new()),
        source_marker: Sha256::digest(marker.as_bytes()).into(),
        resume: Some(ResumedScope {
            key: [0; 32],
            command_id: Uuid::from_u128(42),
            proof_hash: [1; 32],
            exact_handoff: true,
            pipeline: PIPELINE.into(),
            revision: REVISION.into(),
            block: BLOCK.into(),
        }),
        sealed: Mutex::new(None),
        expires: now
            .checked_add(Duration::from_secs(60))
            .context("fixture clock overflow")?,
    };
    let granted = &worker.admission.actor;
    let revoked = Actor {
        issuer: granted.issuer.clone(),
        tenant: granted.tenant.clone(),
        subject_type: granted.subject_type.clone(),
        subject_id: granted.subject_id.clone(),
        cedar: granted.cedar.clone(),
        clearance: Clearance::new(Classification::Public),
    };
    let mut batch = EffectBatch {
        worker: &worker,
        lease: &lease,
        actor: &worker.admission.actor,
        current,
        archives: BTreeMap::new(),
        rechecked: BTreeSet::new(),
        source_override: None,
    };
    let requested = |key: &str, digest: &str| {
        serde_json::from_value::<Vec<RequestedEffect>>(json!([{
            "operation": "transfer", "target": target,
            "destination": "llm", "purpose": "extraction",
            "relatedResource": { "symbol": MAIL_ATTACHMENT_TARGET, "index": 0, "sourceKey": key, "sha256": digest }
        }]))
    };
    let boundary = service.worker_boundary(&worker).await?;
    let relationships = backend.provider.live();
    let mut phase = "fixture";
    assert!(
        service
            .authorize_effects(
                &requested(&attachment, &"1".repeat(64))?,
                &mut batch,
                &mut phase,
                &relationships
            )
            .await
            .is_err()
    );
    assert!(
        service
            .authorize_effects(
                &requested(
                    &attachment.replace(TENANT, "other_tenant"),
                    &digest
                )?,
                &mut batch,
                &mut phase,
                &relationships
            )
            .await
            .is_err()
    );
    assert!(
        service
            .authorize_effects(
                &requested(&attachment, &digest)?,
                &mut batch,
                &mut phase,
                &relationships
            )
            .await
            .is_err()
    );

    engine
        .register_relation("raw", raw.as_ref(), "owner", "user", USER)
        .await?;
    batch.actor = &revoked;
    assert!(
        service
            .authorize_effects(
                &requested(&attachment, &digest)?,
                &mut batch,
                &mut phase,
                &relationships
            )
            .await
            .is_err()
    );
    batch.actor = granted;
    let receipts = service
        .authorize_effects(
            &requested(&attachment, &digest)?,
            &mut batch,
            &mut phase,
            &relationships,
        )
        .await
        .with_context(|| {
            format!("Attachment authorization stopped at {phase}")
        })?;
    assert_eq!(receipts, [None]);
    assert!(
        worker
            .dependencies
            .lock()
            .map_err(|_| RuntimeError::Unavailable)?
            .iter()
            .any(|entry| entry.instance_id == format!("raw:{attachment}"))
    );
    assert!(!service.verify_attachment_receiver_key(&"2a".repeat(32)));
    assert!(service.verify_attachment_receiver_key(&"2b".repeat(32)));
    let deadline = chrono::Utc::now().timestamp_millis() + 15_000;
    let request_id = Uuid::from_u128(42).simple().to_string();
    let begin = serde_json::from_value::<BeginEffects>(json!({
        "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": REVISION,
        "blockId": BLOCK, "sourceObjectId": original_source, "admission": admission,
        "contextId": CONTEXT, "generationId": publication.generation,
        "effects": [{"operation": "transfer", "target": target,
            "destination": "llm", "purpose": "extraction",
            "relatedResource": {"symbol": MAIL_ATTACHMENT_TARGET, "index": 0, "sourceKey": attachment, "sha256": digest,
                "receiver": {"requestId": request_id, "deadlineMs": deadline}}}]
    }))?;
    let authorized = batch
        .source_override
        .as_ref()
        .context("missing authorized input")?;
    let (permit, grant) = service
        .mint_attachment_effect(&begin, &worker, authorized, boundary)?;
    let receiver = |action: &str, tenant: &str, sha256: &str| {
        serde_json::from_value(json!({
            "action": action, "grant": grant, "tenantId": tenant, "sourceKey": attachment,
            "sha256": sha256, "mime": "text/plain", "requestId": request_id,
            "deadlineMs": deadline
        }))
    };
    assert!(
        service
            .attachment_receiver(receiver("consume", "other_tenant", &digest)?)
            .is_err()
    );
    assert!(
        service
            .attachment_receiver(receiver("consume", TENANT, &"0".repeat(64))?)
            .is_err()
    );
    service.attachment_receiver(receiver("consume", TENANT, &digest)?)?;
    assert!(
        service
            .attachment_receiver(receiver("consume", TENANT, &digest)?)
            .is_err()
    );
    assert!(
        service
            .workers
            .permits
            .complete(&permit, TENANT, CONTEXT, false, Instant::now())?
            .is_none()
    );
    assert!(worker.gate.try_lock().is_err());
    let body = storage
        .client
        .get_object()
        .bucket(BUCKET)
        .key(&attachment)
        .send()
        .await?
        .body
        .collect()
        .await?
        .into_bytes();
    assert_eq!(format!("{:x}", Sha256::digest(&body)), digest);
    service.attachment_receiver(receiver("finish", TENANT, &digest)?)?;
    assert!(
        service
            .workers
            .permits
            .complete(&permit, TENANT, CONTEXT, true, Instant::now())?
            .is_some()
    );

    let _revocation_boundary = service.worker_boundary(&worker).await?;
    auth.denied_permissions
        .lock()
        .map_err(|_| RuntimeError::Unavailable)?
        .push(Permission::View);
    assert!(
        service
            .authorize_effects(
                &requested(&attachment, &digest)?,
                &mut batch,
                &mut phase,
                &relationships
            )
            .await
            .is_err()
    );
    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}
