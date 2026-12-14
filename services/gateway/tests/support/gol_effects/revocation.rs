use super::*;

#[tokio::test]
async fn revoked_instance_grant_is_not_recovered_by_traversal() -> Result<()> {
    let authority = serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
    ))?;
    let storage = start_storage().await?;
    let (spice, engine, endpoint) = authority_fixture().await?;
    let service =
        live_service(&storage, authority, &endpoint, "http://127.0.0.1:9")
            .await?;
    check_instance_revocation(&service, &engine, &storage).await?;
    spice.stop().await?;
    storage.container.stop().await?;
    Ok(())
}

/// Check a fresh decision after changing only one concrete object's grant.
/// Registry normally provisions the schema anchor at publication time.
async fn check_instance_revocation(
    service: &GolService,
    engine: &LothEngine,
    storage: &RustFs,
) -> Result<()> {
    use galadril_ontology::instance::{Instance as Record, InstanceBody};

    use super::super::super::instances::{InstanceOperation, resource};

    let backend = service.backend()?;
    let registry = publication_registry(
        storage,
        backend.authority.clone(),
        SAMPLE_PACKAGE,
    )?;
    publish(&registry, None, SAMPLE_PACKAGE).await?;
    let archive = backend.open(TENANT, SAMPLE_PACKAGE, None).await?;
    let ontology =
        authorization_object_id(&format!("{TENANT}/{SAMPLE_PACKAGE}"))
            .into_owned();
    engine
        .register_relation("ontology", &ontology, "parent", "tenant", TENANT)
        .await?;
    engine
        .register_relation("ontology", &ontology, "owner", "user", USER)
        .await?;
    for candidate in &archive
        .provenance()
        .context("missing provenance")?
        .candidates
    {
        let schema = Instance {
            tenant: TENANT.into(),
            owner: candidate.clone(),
            id: "__schema".into(),
        }
        .object_id()
        .context("schema identity")?;
        for (relation, subject, id) in [
            ("scope", "tenant", TENANT),
            ("ontology", "ontology", ontology.as_str()),
            ("metadata_readers", "user", USER),
        ] {
            engine
                .register_relation(
                    "gol_resource",
                    &schema,
                    relation,
                    subject,
                    id,
                )
                .await?;
        }
    }
    let facts = QueryContext {
        region: Some("europe".into()),
        ..Default::default()
    };
    let (definition, _) = service
        .instance_definition(TENANT, USER, &facts, SAMPLE_PACKAGE, "Sample")
        .await?;
    let owner = definition.target()?;
    let (pair, schema) = service
        .instance_definition(TENANT, USER, &facts, SAMPLE_PACKAGE, "Pair")
        .await?;
    assert_eq!(schema.roles.len(), 2);
    let record = Record {
        tenant_id: TENANT.into(),
        installation_id: Uuid::new_v4().to_string(),
        workspace_id: Uuid::new_v4().to_string(),
        actor_id: USER.into(),
        instance_id: Uuid::new_v4().to_string(),
        definition,
        revision: 1,
        state: "active".into(),
        body: InstanceBody {
            fields: BTreeMap::from([
                ("code".into(), json!("A")),
                ("title".into(), json!("Example")),
            ]),
            ..Default::default()
        },
    };
    let id = resource(&record, &owner)?
        .object_id()
        .context("instance identity")?;
    let raw = authorization_object_id("tenant_a/instance-source");
    for (resource_type, resource_id, relation, subject, value) in [
        ("raw", raw.as_ref(), "parent", "tenant", TENANT),
        ("raw", raw.as_ref(), "owner", "user", USER),
        ("gol_resource", id.as_str(), "scope", "tenant", TENANT),
        (
            "gol_resource",
            id.as_str(),
            "ontology",
            "ontology",
            ontology.as_str(),
        ),
        ("gol_resource", id.as_str(), "source", "raw", raw.as_ref()),
    ] {
        engine
            .register_relation(
                resource_type,
                resource_id,
                relation,
                subject,
                value,
            )
            .await?;
    }
    assert!(
        service
            .admit_instance(
                TENANT,
                USER,
                &facts,
                &record,
                InstanceOperation::Write
            )
            .await
            .is_err()
    );
    engine
        .register_relation("gol_resource", &id, "writers", "user", USER)
        .await?;
    service
        .admit_instance(
            TENANT,
            USER,
            &facts,
            &record,
            InstanceOperation::Write,
        )
        .await?;
    assert!(
        service
            .admit_instance(
                TENANT,
                USER,
                &facts,
                &record,
                InstanceOperation::Model
            )
            .await
            .is_err()
    );
    engine
        .register_relation("gol_resource", &id, "readers", "user", USER)
        .await?;
    service
        .admit_instance(
            TENANT,
            USER,
            &facts,
            &record,
            InstanceOperation::Model,
        )
        .await?;
    let mut relation = record.clone();
    relation.definition = pair;
    relation.instance_id = Uuid::new_v4().to_string();
    relation.body = InstanceBody {
        roles: BTreeMap::from([
            ("first".into(), vec![record.instance_id.clone()]),
            ("second".into(), vec![Uuid::new_v4().to_string()]),
        ]),
        ..Default::default()
    };
    assert!(
        service
            .admit_instance(
                TENANT,
                USER,
                &facts,
                &relation,
                InstanceOperation::Read
            )
            .await
            .is_err()
    );
    let relation_id = resource(&relation, &relation.definition.target()?)?
        .object_id()
        .context("relation identity")?;
    for (name, subject, value) in [
        ("scope", "tenant", TENANT),
        ("ontology", "ontology", ontology.as_str()),
        ("source", "raw", raw.as_ref()),
        ("writers", "user", USER),
    ] {
        engine
            .register_relation(
                "gol_resource",
                &relation_id,
                name,
                subject,
                value,
            )
            .await?;
    }
    let validated = service
        .admit_instance(
            TENANT,
            USER,
            &facts,
            &relation,
            InstanceOperation::Write,
        )
        .await?;
    assert_eq!(validated.references.len(), 2);
    let mut foreign = record.clone();
    foreign.workspace_id = Uuid::new_v4().to_string();
    assert!(
        service
            .admit_instance(
                TENANT,
                USER,
                &facts,
                &foreign,
                InstanceOperation::Read
            )
            .await
            .is_err()
    );
    foreign = record.clone();
    foreign.definition.sha256 = "0".repeat(64);
    assert!(
        service
            .admit_instance(
                TENANT,
                USER,
                &facts,
                &foreign,
                InstanceOperation::Read
            )
            .await
            .is_err()
    );
    engine
        .revoke_relation("gol_resource", &id, "readers", "user", USER)
        .await?;
    engine
        .revoke_relation("gol_resource", &id, "writers", "user", USER)
        .await?;
    // A create-only writer reservation must never repair a revoked
    // individual grant on an already provisioned resource.
    let denied = resource(&record, &owner)?;
    ensure!(
        backend
            .provider
            .reserve_writer(
                &denied,
                &format!("raw:{TENANT}/instance-source"),
                USER,
                SAMPLE_PACKAGE,
            )
            .await
            .is_err(),
        "Revoked resource was provisioned again"
    );
    for op in [
        InstanceOperation::Read,
        InstanceOperation::Write,
        InstanceOperation::Model,
    ] {
        assert!(
            service
                .admit_instance(TENANT, USER, &facts, &record, op)
                .await
                .is_err()
        );
    }
    Ok(())
}
