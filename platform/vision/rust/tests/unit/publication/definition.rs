//! Tests immutable publication identity, graph validation and routing
//! decisions.

use std::error::Error;

use serde_json::json;

use super::*;

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const OTHER_REVISION: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

pub(crate) fn definition() -> Vec<u8> {
    json!({
        "name": "mail",
        "sources": [
            {"id": "mail", "topic": "raw", "schema_path": "schemas/mail.avsc"},
            {"id": "alternate", "topic": "raw.alternate", "schema_path": "schemas/mail.avsc"}
        ],
        "pipeline": [
            {"step":"route", "type":"route", "routing": "metadata", "input_from":["mail"],
                "branches":{"allow":["forward"], "skip":["filter"]}},
            {"step":"filter", "type":"filter", "input_from":["route"]},
            {"step":"forward", "type":"forward", "input_from":["route","alternate","route"],
                "params":{"merge":"union"}},
            {"step":"sink", "type":"sink", "input_from":["filter"]},
            {"step":"schedule", "type":"causal", "input_from":["alternate"],
                "params":{"trigger":"cron","cron":"0 * * * *"}}
        ]
    })
    .to_string()
    .into_bytes()
}

#[test]
fn identity_round_trips_for_the_supported_namespace()
-> Result<(), PublicationError> {
    for tenant in ["a", "Acme", "tenant_2-b"] {
        for pipeline in ["a", "mail_v2", "mail-routes"] {
            for revision in
                [REVISION, OTHER_REVISION, "revision_2026-12-05_1200"]
            {
                let identity = PublicationId::new(tenant, pipeline, revision)?;
                assert_eq!(
                    PublicationId::parse(&identity.execution_identity())?,
                    identity
                );
            }
        }
    }

    assert!(
        PublicationId::parse("tenant%2Fother/mail/aaaaaaaaaaaaaaaaaaaa")
            .is_err()
    );
    assert!(PublicationId::parse("tenant/mail/short").is_err());
    assert!(
        PublicationId::parse("tenant/mail/aaaaaaaaaaaaaaaaaaaa/").is_err()
    );
    Ok(())
}

#[test]
fn routes_use_the_declared_order_and_bind_explicit_decisions()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let publication =
        Publication::from_runtime_definition(identity, &definition())?;

    let mail = publication.source("mail").ok_or("missing mail")?;
    let alternate =
        publication.source("alternate").ok_or("missing alternate")?;
    let route = publication.step("route").ok_or("missing route")?;
    let filter = publication.step("filter").ok_or("missing filter")?;

    assert_eq!(mail.entry_steps(), ["route"]);
    assert_eq!(alternate.entry_steps(), ["forward"]);
    assert_eq!(
        route.successors(StepDecision::Branch("allow"))?,
        ["forward"]
    );
    assert_eq!(route.successors(StepDecision::Branch("skip"))?, ["filter"]);
    assert!(
        route
            .successors(StepDecision::Branch("undeclared"))
            .is_err()
    );
    assert!(route.successors(StepDecision::Continue).is_err());
    assert_eq!(filter.successors(StepDecision::Filter(true))?, ["sink"]);
    assert!(filter.successors(StepDecision::Filter(false))?.is_empty());
    assert!(filter.successors(StepDecision::Continue).is_err());
    assert_eq!(publication.scheduled_steps(), ["schedule"]);
    Ok(())
}

#[test]
fn catalogue_rejects_duplicate_revisions_and_distinguishes_tenants()
-> Result<(), PublicationError> {
    let first = PublicationId::new("tenant", "mail", REVISION)?;
    let second = PublicationId::new("other", "mail", REVISION)?;
    let old = PublicationId::new("tenant", "mail", OTHER_REVISION)?;
    let loaded = PublicationCatalog::new([
        Publication::from_runtime_definition(first.clone(), &definition())?,
        Publication::from_runtime_definition(second.clone(), &definition())?,
    ])?;
    assert!(loaded.get(&first).is_some());
    assert!(loaded.get(&second).is_some());
    assert!(loaded.get(&old).is_none());
    assert!(matches!(
        PublicationCatalog::new([
            Publication::from_runtime_definition(
                first.clone(),
                &definition()
            )?,
            Publication::from_runtime_definition(first, &definition())?,
        ]),
        Err(PublicationError::DuplicatePublication)
    ));
    Ok(())
}

#[test]
fn invalid_compiled_graphs_fail_closed() -> Result<(), Box<dyn Error>> {
    for (definition, expected) in [
        (
            json!({"sources": [{"id":"raw","schema_path":"raw.avsc"}],
                "pipeline": [{"step":"work","type":"sink","input_from":["missing"]}]}),
            PublicationError::InvalidDefinition,
        ),
        (
            json!({"sources": [{"id":"raw","schema_path":"raw.avsc"}],
                "pipeline": [{"step":"work","type":"sink","input_from":["work"]}]}),
            PublicationError::InvalidDefinition,
        ),
        (
            json!({"sources": [{"id":"first","schema_path":"raw.avsc"},
                             {"id":"second","schema_path":"raw.avsc"}],
                "pipeline": [{"step":"work","type":"forward","input_from":["first","second"]}]}),
            PublicationError::UnsupportedStreamingGraph,
        ),
        (
            json!({"sources": [{"id":"raw","schema_path":"raw.avsc"}],
                "pipeline": [{"step":"work","type":"pipeline","input_from":["raw"]}]}),
            PublicationError::UnsupportedStreamingGraph,
        ),
    ] {
        let scope = PublicationId::new("tenant", "mail", REVISION)?;
        assert_eq!(
            Publication::from_runtime_definition(
                scope,
                &serde_json::to_vec(&definition)?
            )
            .err(),
            Some(expected)
        );
    }
    Ok(())
}

#[test]
fn logical_inference_is_bound_without_permitting_direct_artifacts()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("one", "mail", REVISION)?;
    let mut definition = json!({
        "name":"mail",
        "sources":[{"id":"mail","topic":"raw","schema_path":"schemas/mail.avsc"}],
        "pipeline":[{"step":"classify","type":"inference","input_from":["mail"],
            "model_requirement":{"slot":"document.summary","capability":"generation"},
            "ontology_required":true,
            "params":{"gol_transfer_symbol_key":"text"}}]
    });
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        &serde_json::to_vec(&definition)?,
    )?;
    let step = publication.step("classify").ok_or("missing logical step")?;
    assert_eq!(step.inference_affinity(), Some("no-model"));
    assert!(step.model().is_none());
    definition
        .pointer_mut("/pipeline/0")
        .and_then(serde_json::Value::as_object_mut)
        .ok_or("missing logical step")?
        .insert("artifact_path".into(), json!("alternative"));
    assert!(
        Publication::from_runtime_definition(
            identity,
            &serde_json::to_vec(&definition)?
        )
        .is_err()
    );
    Ok(())
}
