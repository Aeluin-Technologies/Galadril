//! Tests publication-based routing of initial and successor commands.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::admission::{admit_command, admit_source};
use crate::publication::{PublicationCatalog, PublicationId, ResourceClass};

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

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
