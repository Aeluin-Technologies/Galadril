//! Exercise worker admission against the live Registry and SpiceDB fixtures.

use galadril_registry::domain::PutPipeline;
use galadril_registry::state::GolBindingRecord;

use super::*;
use crate::application::ports::upload_journal::fixture::Journal;
use crate::application::usecases::gol::runtime::OpenOutcome;
use crate::domain::upload::{Session, State};

const RECORD: &str = "fixture.contract::Record";

async fn publish_worker(
    registry: &Registry<memory::MemoryStore>,
) -> Result<String> {
    let draft = registry.put_pipeline(PutPipeline {
        tenant_id: TENANT,
        pipeline_id: PIPELINE,
        name: "Worker",
        owner_id: USER,
        definition: json!({
            "sources":[{"id":"input"}],
            "pipeline":[{
                "step": BLOCK, "type": "inference",
                "input_from": ["input"], "ontology_required": true,
                "model_requirement":{"slot":"summary","capability":"generation"},
                "params":{"gol_transfer_symbol_key":RECORD}
            }]
        }),
        author: USER,
        message: "Publish the worker projection",
        expected_revision_id: None,
        create_only: true,
    }).await?;
    let (_, revision) = registry
        .put_binding(
            TENANT,
            &draft.head_revision_id,
            GolBindingRecord {
                pipeline_id: PIPELINE.into(),
                block_id: BLOCK.into(),
                ontology_id: PACKAGE.into(),
                generation: String::new(),
                source_revision: String::new(),
                symbols: vec![RECORD.into()],
                updated_at_ms: 0,
            },
        )
        .await?;
    registry
        .publish_pipeline(TENANT, PIPELINE, &revision)
        .await?;
    Ok(revision)
}

async fn journal_delivery(
    storage: &RustFs,
    journal: &Journal,
    publication: GolPublication,
    revision: String,
    facts: &QueryContext,
) -> Result<Session> {
    let mut delivery = Session::fixture();
    delivery.tenant = TENANT.into();
    delivery.owner = USER.into();
    delivery.object = SOURCE
        .strip_prefix("raw:")
        .context("Missing raw key")?
        .into();
    delivery.staging = "fixture/staging".into();
    delivery.state = State::Admitted;
    delivery.delegation = "worker-delegation".into();
    delivery.route.pipeline_id = PIPELINE.into();
    delivery.route.block_id = BLOCK.into();
    delivery.route.source_id = "input".into();
    delivery.route.revision_id = revision;
    delivery.route.ontology_id = PACKAGE.into();
    delivery.route.symbol_key = RECORD.into();
    delivery.route.generation = publication.generation;
    delivery.route.source_revision = publication.source_revision;
    delivery.context_hash =
        crate::application::ports::upload_policy::context_hash(facts)?;

    let marker = "worker-upload";
    delivery.admission_hash = Sha256::digest(marker.as_bytes()).to_vec();
    let object = storage
        .client
        .put_object()
        .bucket(BUCKET)
        .key(&delivery.object)
        .metadata("tenant", TENANT)
        .metadata("owner", USER)
        .metadata("authz-origin", "gateway")
        .metadata("authz-gol-admission", marker)
        .metadata("ingestion-sha256", delivery.file.digest_hex()?)
        .checksum_algorithm(aws_sdk_s3::types::ChecksumAlgorithm::Sha256)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"hello"))
        .send()
        .await?;
    delivery.object_etag =
        object.e_tag().context("Missing input revision")?.into();
    journal.reserve(&delivery, facts).await
}

async fn schema_anchor(
    service: &GolService,
    engine: &LothEngine,
) -> Result<String> {
    let archive = service.backend()?.open(TENANT, PACKAGE, None).await?;
    let target = resolve(&archive, RECORD)?;
    let schema = Instance {
        tenant: TENANT.into(),
        owner: owner(&target)?.clone(),
        id: "__schema".into(),
    }
    .object_id()
    .context("Missing schema identity")?;
    let ontology =
        authorization_object_id(&format!("{TENANT}/{PACKAGE}")).into_owned();
    for (relation, subject, value) in [
        ("scope", "tenant", TENANT),
        ("ontology", "ontology", ontology.as_str()),
    ] {
        engine
            .register_relation(
                "gol_resource",
                &schema,
                relation,
                subject,
                value,
            )
            .await?;
    }
    Ok(schema)
}

fn projection(admission: &str, delivery: &Session) -> RuntimeRequest {
    RuntimeRequest {
        projection_publication_sha256: None,
        tenant_id: TENANT.into(),
        pipeline_id: PIPELINE.into(),
        pipeline_revision_id: delivery.route.revision_id.clone(),
        block_id: BLOCK.into(),
        source_object_id: SOURCE.into(),
        admission: admission.into(),
        metadata_target: Some(RECORD.into()),
    }
}

async fn open_projection(
    service: &GolService,
    delivery: &Session,
    admission: &str,
) -> Result<Box<RuntimeLease>> {
    let OpenOutcome::Granted {
        lease,
        delivery_admission: None,
    } = Box::pin(service.runtime_open(projection(admission, delivery)))
        .await?
    else {
        anyhow::bail!("An admitted worker must retain its own admission")
    };
    assert_eq!(lease.generation_id, delivery.route.generation);
    assert_eq!(lease.source_revision, delivery.route.source_revision);
    assert!(
        matches!(lease.symbols.as_slice(),[symbol] if symbol.key==RECORD && symbol.properties.contains_key("title"))
    );
    assert!(lease.schemas.contains_key(RECORD));
    Ok(lease)
}

async fn check_reopening(
    service: &GolService,
    engine: &LothEngine,
    delivery: &Session,
    facts: &QueryContext,
) -> Result<(String, Box<RuntimeLease>)> {
    let locator = service.issue_ingress(delivery, facts).await?;
    assert!(!service.authorize_dispatch(delivery, facts).await?);
    let raw = authorization_object_id(&delivery.object);
    engine
        .register_relation("raw", raw.as_ref(), "owner", "user", USER)
        .await?;
    assert!(service.authorize_dispatch(delivery, facts).await?);
    let admission = service.admit_delivery(delivery, facts).await?;
    assert_ne!(locator, admission);
    assert_eq!(admission, service.admit_delivery(delivery, facts).await?);

    let schema = schema_anchor(service, engine).await?;
    let request = || projection(&admission, delivery);
    assert!(matches!(
        Box::pin(service.runtime_open(request())).await,
        Err(RuntimeError::Denied)
    ));
    engine
        .register_relation(
            "gol_resource",
            &schema,
            "metadata_readers",
            "user",
            USER,
        )
        .await?;
    let first = open_projection(service, delivery, &admission).await?;
    let again = open_projection(service, delivery, &admission).await?;
    assert_eq!(again.context_id, first.context_id);
    assert_eq!(again.schemas, first.schemas);

    engine
        .revoke_relation(
            "gol_resource",
            &schema,
            "metadata_readers",
            "user",
            USER,
        )
        .await?;
    assert!(matches!(
        Box::pin(service.runtime_open(request())).await,
        Err(RuntimeError::Denied)
    ));
    engine
        .register_relation(
            "gol_resource",
            &schema,
            "metadata_readers",
            "user",
            USER,
        )
        .await?;
    let restored = open_projection(service, delivery, &admission).await?;
    assert_eq!(restored.context_id, first.context_id);
    Ok((admission, restored))
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn pinned_worker_rechecks_metadata_and_evidence_on_each_open()
-> Result<()> {
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let registry =
        Arc::new(publication_registry(&storage, authority.clone(), PACKAGE)?);
    let publication = publish(&registry, None, PACKAGE).await?;
    let revision = publish_worker(&registry).await?;
    let running = serve_registry(registry).await?;
    let facts = QueryContext {
        region: Some("europe".into()),
        ..Default::default()
    };
    let journal = Arc::new(Journal::default());
    let delivery =
        journal_delivery(&storage, &journal, publication, revision, &facts)
            .await?;
    let service = worker_gateway(
        &storage,
        authority.clone(),
        &endpoint,
        &running.registry_endpoint,
        Arc::clone(&journal),
        &delivery,
    )
    .await?;
    let (admission, lease) =
        check_reopening(&service, &engine, &delivery, &facts).await?;
    let instance = source_instance_id(
        &Sha256::digest(SOURCE.as_bytes()),
        RECORD,
        "browser",
        "ontology_exploration",
    )?;
    let proposal = json!({"title":"Authorized result"});
    let writer = WorkerSession {
        service: &service,
        delivery: &delivery,
        admission: &admission,
        lease: &lease,
    };
    let receipt = writer.write(&instance, &proposal).await?;
    let reader = worker_gateway(
        &storage,
        authority,
        &endpoint,
        &running.registry_endpoint,
        journal,
        &delivery,
    )
    .await?;
    check_reader(
        &reader, &engine, &delivery, &facts, &instance, &proposal, &receipt,
    )
    .await?;
    drop(running.shutdown);
    running.server.await??;
    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}

async fn worker_gateway(
    storage: &RustFs,
    authority: GolAuthorityConfig,
    endpoint: &str,
    registry_endpoint: &str,
    journal: Arc<Journal>,
    delivery: &Session,
) -> Result<GolService> {
    let mut service =
        live_service(storage, authority, endpoint, registry_endpoint)
            .await?
            .with_ingress_journal(journal);
    service
        .backend
        .as_mut()
        .context("Missing backend")?
        .profile
        .ingress_floors
        .insert(
            format!("{TENANT}/{}", delivery.group),
            Flow::new(Classification::Public),
        );

    Ok(service)
}

struct WorkerSession<'a> {
    service: &'a GolService,
    delivery: &'a Session,
    admission: &'a str,
    lease: &'a RuntimeLease,
}

impl WorkerSession<'_> {
    async fn apply(
        &self,
        effect: &serde_json::Value,
        select_readable: bool,
    ) -> Result<EffectResponse> {
        let request = serde_json::from_value(json!({
            "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": self.delivery.route.revision_id,
            "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": self.admission,
            "contextId": self.lease.context_id, "generationId": self.lease.generation_id,
            "selectReadable": select_readable, "effects": [effect]
        }))?;
        let mut phase = "begin";
        let mut result =
            Box::pin(self.service.begin_effects(request, &mut phase))
                .await
                .with_context(|| {
                    format!("Worker effect stopped at {phase}")
                })?;
        assert!(result.allowed);
        let complete = EffectRequest::Complete(CompleteEffects {
            tenant_id: TENANT.into(),
            pipeline_id: PIPELINE.into(),
            pipeline_revision_id: self.delivery.route.revision_id.clone(),
            block_id: BLOCK.into(),
            source_object_id: SOURCE.into(),
            admission: self.admission.into(),
            context_id: self.lease.context_id.clone(),
            generation_id: self.lease.generation_id.clone(),
            completion: result
                .permit
                .take()
                .context("Missing effect permit")?,
            succeeded: true,
        });
        let closed = Box::pin(
            self.service
                .runtime_effect(complete, EffectAuthority::Worker),
        )
        .await?;
        assert!(closed.allowed);
        Ok(result)
    }

    async fn write(
        &self,
        instance: &str,
        proposal: &serde_json::Value,
    ) -> Result<String> {
        let effect = json!({
            "operation":"write", "target":RECORD, "instanceId":instance,
            "destination":"browser","purpose":"ontology_exploration","proposal":proposal
        });
        let result = self.apply(&effect, false).await?;
        assert!(result.allowed_reads.is_none());
        let Ok([Some(token)]) = <[_; 1]>::try_from(result.receipts) else {
            anyhow::bail!("Expected exactly one signed write")
        };
        let signer = self
            .service
            .backend()?
            .signer
            .as_ref()
            .context("Missing receipt signer")?;
        let receipt = signer.verify(&token, TENANT, instance, proposal)?;
        assert_eq!(receipt.generation, self.lease.generation_id);
        assert_eq!(receipt.source_revision, self.lease.source_revision);
        assert!(
            receipt
                .dependencies
                .iter()
                .any(|d| d.instance_id == SOURCE &&
                    d.revision == self.delivery.object_etag)
        );
        assert!(
            receipt
                .dependencies
                .iter()
                .any(|d| d.instance_id == instance &&
                    d.operation == Operation::Read &&
                    d.target == "fixture.contract::Record.title")
        );
        assert!(
            signer
                .verify(&token, "tenant_b", instance, proposal)
                .is_err()
        );
        assert!(
            signer
                .verify(
                    &token,
                    TENANT,
                    instance,
                    &json!({"title":"substitution"})
                )
                .is_err()
        );
        Ok(token)
    }

    async fn select_title(
        &self,
        instance: &str,
        proposal: &serde_json::Value,
        receipt: &str,
    ) -> Result<bool> {
        let effect = json!({
            "operation":"read", "target":RECORD,"instanceId":instance, "receipt":receipt,
            "destination":"browser","purpose":"ontology_exploration","proposal":proposal,
            "readFields":["title"]
        });
        let result = self.apply(&effect, true).await?;
        assert!(matches!(result.receipts.as_slice(), [None]));
        let Some([selected]) = result.allowed_reads.as_deref() else {
            anyhow::bail!("Expected one decision for the projected title")
        };
        Ok(*selected)
    }
}

/// A second Gateway has no in-memory authorization history for the receipt.
/// A successful read must retain the concrete input for subsequent opens.
async fn check_reader(
    service: &GolService,
    engine: &LothEngine,
    delivery: &Session,
    facts: &QueryContext,
    instance: &str,
    proposal: &serde_json::Value,
    receipt: &str,
) -> Result<()> {
    let admission = service.admit_delivery(delivery, facts).await?;
    let lease = open_projection(service, delivery, &admission).await?;
    let reader = WorkerSession {
        service,
        delivery,
        admission: &admission,
        lease: &lease,
    };
    let archive = service.backend()?.open(TENANT, PACKAGE, None).await?;
    let target = resolve(&archive, RECORD)?;
    let resource = Instance {
        tenant: TENANT.into(),
        owner: owner(&target)?.clone(),
        id: instance.into(),
    }
    .object_id()
    .context("Missing record identity")?;
    engine
        .revoke_relation("gol_resource", &resource, "owner", "user", USER)
        .await?;
    assert!(!reader.select_title(instance, proposal, receipt).await?);
    engine
        .register_relation("gol_resource", &resource, "readers", "user", USER)
        .await?;
    assert!(reader.select_title(instance, proposal, receipt).await?);
    let warm = open_projection(service, delivery, &admission).await?;
    assert_eq!(warm.context_id, lease.context_id);
    engine
        .revoke_relation("gol_resource", &resource, "readers", "user", USER)
        .await?;
    assert!(matches!(
        Box::pin(service.runtime_open(projection(&admission, delivery))).await,
        Err(RuntimeError::Denied)
    ));
    Ok(())
}

mod native;
