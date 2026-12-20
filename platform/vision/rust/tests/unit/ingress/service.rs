//! Tests publication-based routing of initial and successor commands.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::admission::{admit_command, admit_source};
use crate::publication::{PublicationCatalog, PublicationId, ResourceClass};

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

#[test]
fn retrospective_exploration_never_triggers_a_live_investigation() {
    let report = json!({"investigate":true,"parent_run":"a".repeat(64),"discovery":{"findings":[{"active":true}]}});
    let output = Map::from_iter([
        ("data".into(), json!({"prediction":{"partition":report}})),
        (
            "record".into(),
            json!({"gol_value":{"partition_report":report.to_string()}}),
        ),
    ]);
    assert_eq!(active_discovery(&output), Ok(false));
}

#[test]
fn investigation_rejects_an_unbound_or_mismatched_event() {
    let active = json!({
        "investigate":true, "discovery":{"findings":[{"active":true}]}
    });
    let inactive = json!({
        "investigate":true, "discovery":{"findings":[{"active":false}]}
    });
    let disabled = json!({
        "investigate":false, "discovery":{"findings":[{"active":true}]}
    });
    for (prediction, encoded) in [
        (&active, inactive.to_string()),
        (&inactive, active.to_string()),
        (&disabled, disabled.to_string()),
        (&active, "{".to_owned()),
        (&active, " ".repeat(128 * 1024) + &active.to_string()),
    ] {
        let output = Map::from_iter([
            (
                "data".to_owned(),
                json!({"prediction":{"partition":prediction}}),
            ),
            (
                "record".to_owned(),
                json!({"gol_value":{"partition_report":encoded}}),
            ),
        ]);
        assert_eq!(
            active_discovery(&output),
            Err(PublicationError::InvalidDecision),
        );
    }
}

#[test]
fn the_same_observation_and_result_replay_the_same_command_ids()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let definition = json!({
        "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline": [
            {"step":"forward","type":"forward","input_from":["mail"]},
            {"step":"sink","type":"sink","input_from":["forward"]}
        ]
    });
    let runtime = Publication::from_runtime_definition(
        identity.clone(),
        definition.to_string().as_bytes(),
    )?;
    let catalogue = PublicationCatalog::new([runtime])?;
    let source = admit_source(&catalogue, &identity, "tenant", "mail", "raw")?;
    let occurred_at =
        DateTime::from_timestamp_millis(1_500).ok_or("invalid timestamp")?;
    let source_correlation =
        Uuid::parse_str("11111111-2222-4333-8444-555555555555")?;

    let observation = || {
        let record = json!({
            "tenant_id":"tenant",
            "record_id":"record",
            "storage_path":"s3://lake/tenant/raw/file",
            "lineage": {
                "ingestion_id":"ingestion",
                "correlation_id":source_correlation.to_string(),
                "idempotency_key":"record"
            }
        });
        record.as_object().cloned().ok_or("invalid fixture")
    };
    let expected_correlation =
        Uuid::new_v5(&source_correlation, b"mail:record");
    let expected = Uuid::new_v5(
        &expected_correlation,
        format!("pipeline:tenant/mail/{REVISION}:step:forward").as_bytes(),
    );
    let first = entry_commands(
        &source,
        observation()?,
        Some("live-token".into()),
        occurred_at,
    )?;
    let replay = entry_commands(
        &source,
        observation()?,
        Some("fresh-token".into()),
        occurred_at,
    )?;
    let [first] = first.as_slice() else {
        return Err("expected one entry command".into());
    };
    let [replay] = replay.as_slice() else {
        return Err("expected one replayed entry command".into());
    };

    assert_eq!(first.event_id(), expected);
    assert_eq!(first.event_id(), replay.event_id());
    assert_eq!(first.correlation_id(), expected_correlation);
    let admitted = admit_command(&catalogue, first, ResourceClass::Cpu)?;

    let result_id = Uuid::parse_str("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")?;
    let results = successor_commands(
        &admitted,
        result_id,
        first.payload().clone(),
        occurred_at,
    )?;
    let [sink] = results.as_slice() else {
        return Err("expected one sink command".into());
    };

    assert_eq!(sink.event_id(), Uuid::new_v5(&expected, b"step:sink"));
    assert_eq!(sink.correlation_id(), expected_correlation);
    assert_eq!(sink.causation_id(), Some(result_id));
    assert!(sink.admission().is_none());
    assert!(sink.lineage().is_none());
    Ok(())
}

#[test]
fn explicit_ingestion_dispatches_only_the_selected_consumer()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let mut definition = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"text.avsc","parser":"text",
          "group_id":"upload","content_types":["text/plain"],"match_pattern":"^tenant/raw/upload/",
          "ingestion_block":"selected","ingestion":{"destination":"files","ontology_id":"mail",
          "symbol_key":"mail::Document","max_bytes":2048,"effects":["store","read"],
          "formats":[{"extensions":["txt"],"media_type":"text/plain"}]}}],
        "pipeline":[
          {"step":"unrelated","type":"forward","input_from":["mail"],"params":{"gol_transfer_symbol_key":"mail::Document"}},
          {"step":"selected","type":"forward","input_from":["mail"],"params":{"gol_transfer_symbol_key":"mail::Document"}}
        ]
    });
    let compile = |value: &Value| {
        Publication::from_runtime_definition(
            identity.clone(),
            value.to_string().as_bytes(),
        )
    };
    let publication = compile(&definition)?;
    let digest = publication.definition_sha256().to_owned();
    let catalogue = PublicationCatalog::new([publication])?;
    let source = admit_source(&catalogue, &identity, "tenant", "mail", "raw")?;
    let commands = entry_commands(
        &source,
        Map::from_iter([
            ("tenant_id".into(), json!("tenant")),
            ("record_id".into(), json!("r1")),
        ]),
        None,
        chrono::Utc::now(),
    )?;
    let [only] = commands.as_slice() else {
        return Err("unexpected fan-out".into());
    };
    assert_eq!(only.step_id(), "selected");
    let field = "/sources/0/ingestion_block";
    *definition.pointer_mut(field).ok_or("missing selection")? =
        json!("unrelated");
    let alternate = compile(&definition)?;
    assert_ne!(alternate.definition_sha256(), digest);
    assert_eq!(
        alternate
            .source("mail")
            .ok_or("missing source")?
            .entry_steps(),
        ["unrelated"]
    );
    *definition.pointer_mut(field).ok_or("missing selection")? =
        json!("missing");
    assert!(compile(&definition).is_err());
    Ok(())
}
