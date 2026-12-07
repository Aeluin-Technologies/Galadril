//! Tests canonical input fingerprints used by execution admission.

use std::error::Error;

use super::CommandInputDigest;
use crate::admission::{AdmissionError, PipelineCommand};

fn command(
    payload: &str,
    attributes: &str,
    entity: &str,
    transport: &str,
) -> Result<PipelineCommand, AdmissionError> {
    PipelineCommand::decode(
        format!(
            r#"{{"schema_version":1,
                "event_id":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22",
                "correlation_id":"6f9778e4-8e90-4aeb-8884-f60ff5b517e0",
                "causation_id":"96714d5b-bb77-49ed-8db7-1c8b5135c32e",
                "tenant_id":"tenant","pipeline":"tenant/mail/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "step":"forward","step_type":"forward","resource_class":"cpu",
                "payload":{payload},"attributes":{attributes},"entity_id":"{entity}",{transport}}}"#
        )
        .as_bytes(),
    )
}

#[test]
fn a_handoff_binds_immutable_inputs_across_retries_and_object_order()
-> Result<(), Box<dyn Error>> {
    const ADMITTED: &str = r#""occurred_at":"2026-12-07T10:00:00Z","attempt":0,"admission":"initial""#;
    const REPLAYED: &str = r#""occurred_at":"2026-12-07T10:02:00Z","attempt":1,"lineage":"signed-proof""#;
    let payload = r#"{"items":[true,null],"record":{"source":"original","value":9007199254740993}}"#;
    let attributes = r#"{"topic":"mail.raw","source":"raw"}"#;
    let admitted = command(
        r#"{"record":{"value":9007199254740993,"source":"original"},"items":[true,null]}"#,
        r#"{"source":"raw","topic":"mail.raw"}"#,
        "entity-a",
        ADMITTED,
    )?;
    let replayed = command(payload, attributes, "entity-a", REPLAYED)?;
    let changed = command(
        r#"{"items":[true,null],"record":{"source":"original","value":9007199254740992}}"#,
        attributes,
        "entity-a",
        REPLAYED,
    )?;
    let other_entity = command(payload, attributes, "entity-b", REPLAYED)?;

    let fingerprint = CommandInputDigest::calculate(&admitted)?;
    assert!(fingerprint == CommandInputDigest::calculate(&replayed)?);
    assert!(fingerprint != CommandInputDigest::calculate(&changed)?);
    assert!(fingerprint != CommandInputDigest::calculate(&other_entity)?);
    let wire = serde_json::to_value(fingerprint)?;
    assert_eq!(
        wire.get("version").and_then(serde_json::Value::as_u64),
        Some(1)
    );
    assert!(
        wire.get("sha256")
            .and_then(serde_json::Value::as_str)
            .is_some_and(|digest| digest.len() == 64)
    );
    Ok(())
}
