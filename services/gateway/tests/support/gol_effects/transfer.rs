use super::*;

#[tokio::test]
async fn registry_published_transfer_uses_live_spicedb_and_issues_a_single_use_handoff()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use galadril_registry::domain::PutPipeline;
    use galadril_registry::grpc::RegistryGrpc;
    use galadril_registry::proto::registry_server::Registry as RegistryRpc;
    use galadril_registry::proto::{
        ExecutableCapabilityState, SetExecutableCapabilityActivationRequest,
    };
    use galadril_registry::state::GolBindingRecord;

    const CAPABILITY: &str = "fixture.algorithm.approved";
    const VERSION: &str = "1.0.0";
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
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
    let RunningRegistry {
        registry_endpoint,
        shutdown,
        server,
    } = serve_registry(Arc::clone(&registry)).await?;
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
        .metadata(
            "ingestion-sha256",
            format!("{:x}", Sha256::digest(b"fixture")),
        )
        .checksum_algorithm(aws_sdk_s3::types::ChecksumAlgorithm::Sha256)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"fixture"))
        .send()
        .await?;
    let source_revision =
        object.e_tag().context("missing fixture object revision")?;

    let journal = Arc::new(
        crate::application::ports::upload_journal::fixture::Journal::default(),
    );
    journal_raw(
        journal.as_ref(),
        raw_key,
        source_revision,
        marker,
        base64::Engine::encode(
            &base64::engine::general_purpose::STANDARD,
            Sha256::digest(b"fixture"),
        ),
    )
    .await?;
    let service =
        live_service(&storage, authority, &endpoint, &registry_endpoint)
            .await?
            .with_ingress_journal(journal);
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
        projection: None,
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
        read_budget: Default::default(),
        worker: &worker,
        lease: &lease,
        actor: &worker.admission.actor,
        current: Arc::new(current),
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
    let accepted = Box::pin(service.begin_effects(request, &mut phase))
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
    let closed = Box::pin(service.runtime_effect(serde_json::from_value(json!({
        "tenantId": TENANT, "pipelineId": PIPELINE, "pipelineRevisionId": revision,
        "blockId": BLOCK, "sourceObjectId": SOURCE, "admission": admission,
        "contextId": CONTEXT, "generationId": generation,
        "completion": completion, "succeeded": true,
    }))?, EffectAuthority::Worker)).await?;
    assert!(closed.allowed);
    assert!(worker.gate.try_lock().is_ok());
    assert!(!worker.invalid.load(Ordering::Acquire));
    ensure!(
        matches!(
            Box::pin(
                service.runtime_effect(begin()?, EffectAuthority::Worker)
            )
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
            Box::pin(
                service.runtime_effect(begin()?, EffectAuthority::Worker)
            )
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
        Box::pin(service.runtime_effect(begin()?, EffectAuthority::Worker))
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
    let closed =
        Box::pin(service.runtime_effect(complete()?, EffectAuthority::Worker))
            .await?;
    assert!(closed.allowed);
    assert!(worker.invalid.load(Ordering::Acquire));
    assert!(worker.gate.try_lock().is_ok());
    assert!(matches!(
        Box::pin(service.runtime_effect(complete()?, EffectAuthority::Worker))
            .await,
        Err(RuntimeError::Denied)
    ));

    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}
