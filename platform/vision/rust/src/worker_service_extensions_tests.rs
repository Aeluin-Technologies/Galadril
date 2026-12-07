use std::error::Error;

use serde_json::json;

use super::*;

fn object(value: Value) -> Result<Map<String, Value>, Box<dyn Error>> {
    match value {
        Value::Object(fields) => Ok(fields),
        _ => Err("fixture must be a JSON object".into()),
    }
}

#[test]
fn law_projection_cannot_replace_the_admitted_source()
-> Result<(), Box<dyn Error>> {
    let source =
        json!({"storage_path":"s3://lake/tenant/raw/file","provenance":9});
    let original = object(
        json!({"record":source,"keep":true,"law_dossier":{"id":"input"}}),
    )?;
    let replacement = object(json!({
        "record":{"storage_path":"s3://lake/other/raw/file"},
        "keep":true,"law_dossier":{"id":"normalized"}
    }))?;
    assert!(
        Algorithm::LawDossier
            .project(&original, replacement)
            .is_err()
    );
    let permitted = object(json!({
        "record":source,"keep":true,"law_dossier":{"id":"normalized"}
    }))?;
    assert_eq!(
        Algorithm::LawDossier
            .project(&original, permitted)?
            .get("record"),
        original.get("record"),
    );
    Ok(())
}

#[test]
fn causal_receipts_reject_unknown_state_and_fields()
-> Result<(), Box<dyn Error>> {
    let key = "a".repeat(64);
    for invalid in [
        json!({"status":"success","cache_key":"not-a-digest"}),
        json!({"status":"success","cache_key":key,"other":"secret"}),
        json!({"status":"skipped","cache_key":key,"reason":"unknown"}),
        json!({"status":"skipped","cache_key":key}),
        json!({"status":"failed","cache_key":key,"reason":"cache_hit"}),
    ] {
        assert!(validate_causal_receipt(&object(invalid)?).is_err());
    }
    assert!(matches!(
        validate_causal_receipt(&object(
            json!({"status":"failed","cache_key":key})
        )?)?,
        CausalStatus::Failed
    ));
    assert!(matches!(
        validate_causal_receipt(&object(
            json!({"status":"skipped","cache_key":key,"reason":"cache_hit"})
        )?)?,
        CausalStatus::Completed
    ));
    Ok(())
}

#[test]
fn email_projection_preserves_source_fields_and_validates_participant_shape()
-> Result<(), Box<dyn Error>> {
    let source = json!({
        "storage_path":"s3://lake/tenant/raw/file",
        "raw_payload":{"metadata":{"message_id":"source"}},
        "timestamp":"2026-12-07T12:00:00Z",
    });
    let original = object(json!({"record":source,"keep":true}))?;
    let mut record = object(source)?;
    record.insert("event_type".to_owned(), json!("Observation"));
    record.insert(
        "gol_symbol_key".to_owned(),
        json!("communication.mail::Message"),
    );
    record.insert(
        "gol_value".to_owned(),
        json!({"id":"source","date":null,"subject":"mail"}),
    );
    let entry = json!({
        "resolved_entity_id":format!("email_party_{}", "a".repeat(64)),
        "state_type":"email_participant"
    });
    let allowed = object(json!({"record":record,"data":[entry],"keep":true}))?;
    assert_eq!(
        Algorithm::Email.project(&original, allowed)?.get("keep"),
        Some(&json!(true))
    );

    record.insert(
        "raw_payload".to_owned(),
        json!({"metadata":{"message_id":"change"}}),
    );
    assert!(
        Algorithm::Email
            .project(
                &original,
                object(json!({"record":record,"data":[entry],"keep":true}))?,
            )
            .is_err()
    );
    Ok(())
}

#[test]
fn memory_receipt_only_overlays_the_committed_passage_count()
-> Result<(), Box<dyn Error>> {
    let source = object(json!({
        "record":{"storage_path":"s3://lake/tenant/raw/file","provenance":"provided"},
        "data":{"evidence":"keep"},
        "indexed_units":99,
    }))?;
    let projection =
        hipporag2_projection(&source, object(json!({"indexed_units":2}))?)?;
    assert_eq!(projection.get("record"), source.get("record"));
    assert_eq!(projection.get("data"), source.get("data"));
    assert_eq!(projection.get("indexed_units"), Some(&json!(2)));

    for malformed in [
        json!({}),
        json!({"indexed_units":0}),
        json!({"indexed_units":-1}),
        json!({"indexed_units":129}),
        json!({"indexed_units":2.0}),
        json!({"indexed_units":"2"}),
        json!({"indexed_units":true}),
        json!({"indexed_units":2,"record":{"storage_path":"s3://lake/other/raw/file"}}),
    ] {
        assert!(hipporag2_projection(&source, object(malformed)?).is_err());
    }
    Ok(())
}
