//! Tests observation normalization and tenant provenance checks.

use std::error::Error;

use serde_json::json;

use super::*;

fn payload() -> Map<String, Value> {
    let Value::Object(payload) = json!({
        "id": "raw-record",
        "timestamp": 1000,
        "ingested_at": 2000,
        "source": "fallback",
        "storage_path": "s3://lake/tenant/raw/a%2Fb",
        "mime_type": "text/plain",
        "content": "first-party fixture",
        "authz": {
            "tenant": "tenant:tenant",
            "source_principal": "service:intake",
            "execution_identity": "service:intake",
            "authentication_provenance": "store-event",
            "delegation_id": "delegation",
            "requested_permission": "materialize",
            "requested_resource": "raw:tenant/raw/a%2Fb",
            "gol_admission": "signed-admission",
            "tuples": [{"resource":"raw:tenant/raw/a%2Fb","relation":"parent","subject":"tenant:tenant"}]
        },
        "observation": {
            "observation_id":"evidence",
            "source":{"source_id":"mail","source_kind":"email","bucket":"lake","object_key":"tenant/raw/a%2Fb"},
            "input_type":"TEXT",
            "event_time":1100,
            "event_time_end":1200,
            "ingestion_time":2100,
            "payload":{"uri":"s3://lake/tenant/raw/a%2Fb","media_type":"text/plain","size_bytes":10,"content_hash":"etag","hash_algorithm":"S3_ETAG"},
            "quality":{"confidence":0.8},
            "spatial":{"latitude":45.7,"longitude":4.8},
            "lineage":{"ingestion_id":"ingestion","source_event_id":"source_event","correlation_id":"11111111-2222-4333-8444-555555555555","schema_version":"1","idempotency_key":"evidence"},
            "concurrent_group_id":"group"
        }
    }) else {
        return Map::new();
    };
    payload
}

#[test]
fn normalizes_intake_observation_without_exposing_live_admission_in_the_record()
-> Result<(), Box<dyn Error>> {
    let now =
        DateTime::from_timestamp_millis(10_000).ok_or("invalid clock")?;
    let item = normalize_intake("tenant", "mail", payload(), now)?;
    assert_eq!(item.source_hint(), "mail");

    let (record, admission) = item.into_parts();
    let record = Value::Object(record);
    assert_eq!(admission.as_deref(), Some("signed-admission"));
    assert_eq!(
        record.pointer("/record_id").and_then(Value::as_str),
        Some("evidence")
    );
    assert_eq!(
        record.pointer("/event_type").and_then(Value::as_str),
        Some("DocumentPublished")
    );
    assert_eq!(
        record
            .pointer("/lineage/idempotency_key")
            .and_then(Value::as_str),
        Some("evidence")
    );
    assert_eq!(
        record.pointer("/spatial/latitude").and_then(Value::as_f64),
        Some(45.7)
    );
    assert_eq!(
        record
            .pointer("/raw_payload/content")
            .and_then(Value::as_str),
        Some("first-party fixture")
    );
    assert!(record.pointer("/admission").is_none());
    assert!(record.pointer("/raw_payload/authz/gol_admission").is_none());
    Ok(())
}

#[test]
fn rejects_conflicting_tenants_and_different_exact_source_keys()
-> Result<(), Box<dyn Error>> {
    let now =
        DateTime::from_timestamp_millis(10_000).ok_or("invalid clock")?;
    let mut conflicting = payload();
    conflicting.insert("tenant_id".to_owned(), json!("other"));
    assert!(matches!(
        normalize_intake("tenant", "mail", conflicting, now),
        Err(NormalizationError::Authorization)
    ));

    let mut other_key = payload();
    let authz = other_key
        .get_mut("authz")
        .and_then(Value::as_object_mut)
        .ok_or("no authorized context")?;
    authz.insert("requested_resource".to_owned(), json!("raw:tenant/raw/a/b"));
    assert!(matches!(
        normalize_intake("tenant", "mail", other_key, now),
        Err(NormalizationError::Authorization)
    ));
    Ok(())
}

#[test]
fn legacy_text_record_keeps_source_and_timestamp() -> Result<(), Box<dyn Error>>
{
    let now =
        DateTime::from_timestamp_millis(10_000).ok_or("invalid clock")?;
    let mut legacy = payload();
    legacy.remove("observation");
    let item = normalize_intake("tenant", "text_source", legacy, now)?;
    assert_eq!(item.source_hint(), "fallback");

    let (record, _) = item.into_parts();
    assert_eq!(
        record.get("record_id").and_then(Value::as_str),
        Some("raw-record")
    );
    assert_eq!(
        record.get("timestamp").and_then(Value::as_str),
        Some("1970-01-01T00:00:01.000Z")
    );
    assert_eq!(
        record.get("input_type").and_then(Value::as_str),
        Some("text")
    );
    Ok(())
}
