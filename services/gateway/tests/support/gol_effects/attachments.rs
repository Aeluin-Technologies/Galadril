use super::*;

#[tokio::test]
async fn related_resource_requires_the_current_raw_owner_and_releases_only_exact_bytes()
-> Result<()> {
    let authority: GolAuthorityConfig = serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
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

    let journal = Arc::new(
        crate::application::ports::upload_journal::fixture::Journal::default(),
    );
    for (key, media_type, document) in [
        (attachment.as_str(), "text/plain", bytes.to_vec()),
        (original.as_str(), "application/json", envelope),
    ] {
        let checksum = base64::Engine::encode(
            &base64::engine::general_purpose::STANDARD,
            Sha256::digest(&document),
        );
        let written = storage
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
            .metadata(
                "ingestion-sha256",
                format!("{:x}", Sha256::digest(&document)),
            )
            .checksum_algorithm(aws_sdk_s3::types::ChecksumAlgorithm::Sha256)
            .content_type(media_type)
            .body(aws_sdk_s3::primitives::ByteStream::from(document))
            .send()
            .await?;
        journal_raw(
            journal.as_ref(),
            key,
            written.e_tag().context("missing etag")?,
            marker,
            checksum,
        )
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
        partition_readers: std::sync::OnceLock::new(),
        analytics_causal: std::sync::OnceLock::new(),
        registry: galadril_registry::grpc::registry_client(
            "http://127.0.0.1:9",
        )?,
        identity: identity(true),
        iam: Arc::new(MemoryIamStore::default().with_gol_clearance(
            TENANT,
            USER,
            Clearance::new(Classification::Restricted),
        )),
        auth: std::sync::Arc::clone(&auth) as _,
        admissions: super::super::super::admission::AdmissionRegistry::new(
            8,
            Duration::from_secs(60),
        )?,
        workers: Workers::new()?,
        native_settlements: None,
        backend: Some(Backend {
            compiler: authority.compiler_profile()?,
            provider: super::super::super::spicedb::SpiceDb::connect(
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
            attachment_receiver_key: Some(
                super::super::super::to_channel_key(&[43; 32]),
            ),
            document_receiver_key: None,
            document_transfers: super::super::super::DocumentTransfers::new(),
            signer: Some(ReceiptSigner::new(&KEY)?),
            stores: RwLock::new(BTreeMap::new()),
        }),
    }
    .with_ingress_journal(journal);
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
        projection: None,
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
        detached: false,
        ingress_route: None,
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
            producer: None,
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
        read_budget: Default::default(),
        worker: &worker,
        lease: &lease,
        actor: &worker.admission.actor,
        current: Arc::new(current),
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
