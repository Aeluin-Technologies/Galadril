//! Exercise durable settlement from an authenticated, resumed Native stage.

use super::*;
use crate::application::usecases::gol::receipts::{
    CommandHandoff, NativeAuthorizationBinding, NativeCapability,
};
use crate::gol_native_settlement_test_fixture::NativeSettlementFixture;

async fn publish_filter(
    registry: &Registry<memory::MemoryStore>,
) -> Result<String> {
    let draft = registry.put_pipeline(PutPipeline {
        tenant_id: TENANT,
        pipeline_id: PIPELINE,
        name: "Native filter",
        owner_id: USER,
        definition: json!({
            "sources":[{"id":"input"}],
            "pipeline":[{
                "step":BLOCK,"type":"filter","input_from":["input"],
                "ontology_required":true,
                "params":{
                    "gol_transfer_symbol_key":RECORD,
                    "conditions":[{"field":"title","operator":"equals","value":"hello"}]
                }
            }]
        }),
        author: USER,
        message: "Bind native filter",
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

/// Fixture boundary at the admitted broker command. Its exact digest is
/// verified again by Gateway against the immutable native publication.
async fn admitted_command(
    service: &GolService,
    delivery: &Session,
    facts: QueryContext,
    command: &CommandHandoff,
) -> Result<(String, String)> {
    let actor = service.actor(TENANT, USER).await?;
    let backend = service.backend()?;
    let archive = backend.open(TENANT, PACKAGE, None).await?;
    let signer = backend.signer.as_ref().context("Missing fixture signer")?;
    let origin = LineageOrigin {
        issuer: actor.issuer.to_string(),
        subject_id: USER.into(),
        source_object_id: SOURCE.into(),
        source_revision: delivery.object_etag.clone(),
        source_marker: delivery.admission_hash.as_slice().try_into()?,
        pipeline_id: PIPELINE.into(),
        pipeline_revision_id: delivery.route.revision_id.clone(),
        producer_block: Some(BLOCK.into()),
        handoff: Some(command.clone()),
        pins: BTreeMap::from([(
            PACKAGE.into(),
            delivery.route.generation.clone(),
        )]),
    };
    let dependencies = BTreeSet::from([Dependency {
        ontology: String::new(),
        target: String::new(),
        instance_id: SOURCE.into(),
        revision: delivery.object_etag.clone(),
        operation: Operation::Read,
    }]);
    let instance = source_instance_id(
        &Sha256::digest(SOURCE.as_bytes()),
        RECORD,
        "kafka",
        "pipeline_dispatch",
    )?;
    let lineage = signer
        .batch()
        .prepare(
            &ReceiptScope {
                tenant: TENANT,
                target: &resolve(&archive, RECORD)?,
                instance_id: &instance,
                generation: &delivery.route.generation,
                source_revision: &delivery.route.source_revision,
                dependencies: &dependencies,
                lineage: Some(&origin),
            },
            &Flow::new(Classification::Public),
            &serde_json::Value::Null,
        )?
        .publish()?;
    let receipt = signer.verify_lineage(
        &lineage,
        TENANT,
        SOURCE,
        PIPELINE,
        &delivery.route.revision_id,
    )?;
    assert!(receipt.verify_lookup_input(
        BLOCK,
        command.command_id,
        command.input_digest
    )?);
    let proof_hash: [u8; 32] = Sha256::digest(lineage.as_bytes()).into();
    let admission = service.admit_resumed(ResumedWorker {
        authority: ResumeAuthority {
            actor,
            facts,
            input: VerifiedInput {
                source_object_id: SOURCE.into(),
                revision: delivery.object_etag.as_str().into(),
                flow: receipt.flow,
            },
        },
        scope: ResumedScope {
            key: Sha256::new()
                .chain_update(command.command_id.as_bytes())
                .chain_update(proof_hash)
                .chain_update(BLOCK)
                .finalize()
                .into(),
            command_id: command.command_id,
            proof_hash,
            exact_handoff: true,
            producer: origin.producer_block,
            pipeline: PIPELINE.into(),
            revision: delivery.route.revision_id.clone(),
            block: BLOCK.into(),
        },
        dependencies: receipt.dependencies,
        pins: origin.pins,
        source_marker: origin.source_marker,
        sealed: None,
    })?;
    Ok((admission, lineage))
}

async fn check_native_permit(
    service: &GolService,
    delivery: &Session,
    facts: QueryContext,
) -> Result<()> {
    let command = CommandHandoff {
        command_id: Uuid::new_v4(),
        block_id: BLOCK.into(),
        input_digest: Some(serde_json::from_value(
            json!({"version":1,"sha256":"aa".repeat(32)}),
        )?),
    };
    let (admission, lineage) =
        admitted_command(service, delivery, facts, &command).await?;
    let mut request = projection(&admission, delivery);
    request.metadata_target = None;
    let OpenOutcome::Granted { lease, .. } =
        Box::pin(service.runtime_open(request)).await?
    else {
        anyhow::bail!("Native execution was not admitted")
    };
    let begin = |digest: &str| {
        serde_json::from_value::<EffectRequest>(json!({
            "tenantId":TENANT,"pipelineId":PIPELINE,"pipelineRevisionId":delivery.route.revision_id,
            "blockId":BLOCK,"sourceObjectId":SOURCE,"admission":admission,
            "contextId":lease.context_id,"generationId":lease.generation_id,
            "nativeRunning":{"lineage":lineage,"inputDigest":{"version":1,"sha256":digest},
                             "attempt":0,"capability":"filter"},
            "effects":[{"operation":"transfer","target":RECORD,"destination":"kafka","purpose":"pipeline_dispatch"}]
        }))
    };
    assert!(matches!(
        Box::pin(service.runtime_effect(
            begin(&"bb".repeat(32))?,
            EffectAuthority::Worker
        ))
        .await,
        Err(RuntimeError::Denied)
    ));
    let issued = Box::pin(
        service
            .runtime_effect(begin(&"aa".repeat(32))?, EffectAuthority::Worker),
    )
    .await?;
    assert!(issued.native_authorization.is_none());
    let permit = issued.permit.context("Missing reserved native permit")?;
    let complete = |generation: &str| {
        serde_json::from_value::<EffectRequest>(json!({
            "tenantId":TENANT,"pipelineId":PIPELINE,"pipelineRevisionId":delivery.route.revision_id,
            "blockId":BLOCK,"sourceObjectId":SOURCE,"admission":admission,
            "contextId":lease.context_id,"generationId":generation,
            "completion":permit,"succeeded":true
        }))
    };
    assert!(matches!(
        Box::pin(
            service
                .runtime_effect(complete("foreign")?, EffectAuthority::Worker)
        )
        .await,
        Err(RuntimeError::Denied)
    ));
    let confirmed = Box::pin(service.runtime_effect(
        complete(&lease.generation_id)?,
        EffectAuthority::Worker,
    ))
    .await?;
    let token = confirmed
        .native_authorization
        .context("Missing settled proof")?;
    let binding = NativeAuthorizationBinding {
        tenant: TENANT,
        source: SOURCE,
        pipeline: PIPELINE,
        revision: &delivery.route.revision_id,
        command: &command,
        command_proof_hash: Sha256::digest(lineage.as_bytes()).into(),
        attempt: 0,
        capability: NativeCapability::Filter,
        transfer_target: RECORD,
    };
    let signer = service
        .backend()?
        .signer
        .as_ref()
        .context("Missing signer")?;
    signer.verify_native_authorization(&token, &binding)?;
    assert!(
        signer
            .verify_native_authorization(
                &token,
                &NativeAuthorizationBinding {
                    attempt: 1,
                    ..binding
                }
            )
            .is_err()
    );
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn native_permit_binds_input_and_withholds_proof_until_exact_completion()
-> Result<()> {
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let settlements = NativeSettlementFixture::start().await?;
    let registry =
        Arc::new(publication_registry(&storage, authority.clone(), PACKAGE)?);
    let publication = publish(&registry, None, PACKAGE).await?;
    let revision = publish_filter(&registry).await?;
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
        authority,
        &endpoint,
        &running.registry_endpoint,
        journal,
        &delivery,
    )
    .await?
    .with_native_settlements(settlements.connect().await?);
    let schema = schema_anchor(&service, &engine).await?;
    engine
        .register_relation(
            "gol_resource",
            &schema,
            "metadata_readers",
            "user",
            USER,
        )
        .await?;
    let raw = authorization_object_id(&delivery.object);
    engine
        .register_relation("raw", raw.as_ref(), "owner", "user", USER)
        .await?;
    check_native_permit(&service, &delivery, facts).await?;
    drop(running.shutdown);
    running.server.await??;
    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}
