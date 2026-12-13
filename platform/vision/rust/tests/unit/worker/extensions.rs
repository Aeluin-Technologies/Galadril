//! Tests plugin projection boundaries and validation of scientific receipts.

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
fn a_dossier_proposal_cannot_replace_the_admitted_source()
-> Result<(), Box<dyn Error>> {
    let source =
        json!({"storage_path":"s3://lake/tenant/raw/file","provenance":9});
    let original = object(
        json!({"record":source,"keep":true,"law_dossier":{"id":"input"}}),
    )?;
    let projection = PluginProjection::new("data", "dossier", 1)?;
    let replacement = object(json!({
        "record":{"storage_path":"s3://lake/other/raw/file"},
        "proposal":{"id":"normalized"}
    }))?;
    assert!(projection.project(&original, replacement).is_err());
    let permitted = object(json!({"proposal":{"id":"normalized"}}))?;
    let projected = projection.project(&original, permitted)?;
    assert_eq!(projected.get("record"), original.get("record"));
    assert_eq!(projected.get("law_dossier"), original.get("law_dossier"));
    assert_eq!(
        projected.get("algorithm_results"),
        Some(&json!({"dossier":{"id":"normalized"}}))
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
fn a_mail_proposal_cannot_create_host_ontology_fields()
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
    record.insert("gol_value".to_owned(), json!({"id":"source"}));
    let entry = json!({
        "resolved_entity_id":format!("email_party_{}", "a".repeat(64)),
        "state_type":"email_participant"
    });
    let projection = PluginProjection::new(
        "record.raw_payload.metadata",
        "participants",
        1,
    )?;
    assert!(
        projection
            .project(
                &original,
                object(json!({
                    "record":record,"data":[entry],"proposal":[entry]
                }))?
            )
            .is_err()
    );
    let projected =
        projection.project(&original, object(json!({"proposal":[entry]}))?)?;
    assert_eq!(projected.get("record"), original.get("record"));
    assert_eq!(projected.get("keep"), Some(&json!(true)));
    assert!(projected.get("data").is_none());
    assert_eq!(
        projected.get("algorithm_results"),
        Some(&json!({"participants":[entry]}))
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
        hipporag2_projection(&source, &object(json!({"indexed_units":2}))?)?;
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
        assert!(hipporag2_projection(&source, &object(malformed)?).is_err());
    }
    Ok(())
}

#[test]
fn neutral_projection_only_updates_the_approved_namespace()
-> Result<(), Box<dyn Error>> {
    let source = json!({"raw_payload":{"content":"sample"},"storage_path":"s3://lake/tenant/raw/file"});
    let original = object(
        json!({"record":source,"keep":true,"algorithm_results":{"previous":{"count":2}}}),
    )?;
    let projection =
        PluginProjection::new("record.raw_payload.content", "neutral", 1)?;
    assert_eq!(projection.input(&original)?, json!("sample"));

    let forged =
        object(json!({"proposal":{"count":1},"record":{"raw_payload":{}}}))?;
    assert!(projection.project(&original, forged).is_err());
    let permitted = object(json!({"proposal":{"count":1}}))?;
    let result = projection.project(&original, permitted)?;
    assert_eq!(result.get("record"), original.get("record"));
    assert_eq!(
        result.get("algorithm_results"),
        Some(&json!({"previous":{"count":2},"neutral":{"count":1}}))
    );
    assert!(
        PluginProjection::new("record.storage_path", "neutral", 1).is_err()
    );
    assert!(
        PluginProjection::new("record.raw_payload.content", "neutral", 2)
            .is_err()
    );
    Ok(())
}

#[test]
fn neutral_binding_rejects_artifact_substitution_and_changed_publication()
-> Result<(), Box<dyn Error>> {
    let digest = "a".repeat(64);
    let publication = |version: &str| {
        let wire = serde_json::to_vec(&json!({
            "name": "fixture",
            "sources":[{"id":"source","topic":"raw","schema_path":"raw.avsc"}],
            "pipeline":[{"step":"count","type":"algorithm","input_from":["source"],
                "capability_id":"signalprobe.algorithm.count","capability_version":version,
                "capability_binding":{"artifact_sha256":digest,"projection_version":1,
                    "input_path":"record.raw_payload.content","output_key":"count"}}]
        }))?;
        Ok::<_, Box<dyn Error>>(Publication::from_runtime_definition(
            crate::publication::PublicationId::new(
                "tenant",
                "fixture",
                "0123456789abcdef0123456789abcdef",
            )?,
            &wire,
        )?)
    };
    let pinned = publication("7.2.1")?;
    let original = pinned.step("count").ok_or("missing original step")?;
    assert!(
        PluginCapability::compile(
            &pinned,
            original,
            &crate::ArtifactDigest::try_from("b".repeat(64))?
        )
        .is_err()
    );

    let capability = PluginCapability::compile(
        &pinned,
        original,
        &crate::ArtifactDigest::try_from(digest.clone())?,
    )?;
    assert!(capability.matches(&pinned, original));
    let substituted = publication("7.2.2")?;
    let replacement = substituted
        .step("count")
        .ok_or("missing substituted step")?;
    assert!(!capability.matches(&substituted, replacement));

    Ok(())
}

#[test]
fn artifact_digest_preserves_wire_format_and_rejects_noncanonical_values()
-> Result<(), Box<dyn std::error::Error>> {
    let canonical = "ab".repeat(32);
    let digest: crate::ArtifactDigest =
        serde_json::from_value(serde_json::Value::String(canonical.clone()))?;

    assert_eq!(
        serde_json::to_value(digest)?,
        serde_json::Value::String(canonical)
    );
    for malformed in ["AB".repeat(32), "g0".repeat(32), "ab".repeat(31)] {
        assert!(
            serde_json::from_value::<crate::ArtifactDigest>(
                serde_json::Value::String(malformed)
            )
            .is_err()
        );
    }

    Ok(())
}
