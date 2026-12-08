//! Tests command admission against trusted publication and delivery
//! coordinates.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::publication::PublicationError;

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn catalogue() -> Result<PublicationCatalog, PublicationError> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let definition = json!({
        "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline": [
            {"step":"forward","type":"forward","input_from":["mail"]},
            {"step":"sink","type":"sink","input_from":["forward"]}
        ]
    });
    let runtime = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    PublicationCatalog::new([runtime])
}

fn wire() -> Value {
    json!({
        "schema_version": 1,
        "event_id": "51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id": "7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "occurred_at": "2026-12-05T10:00:00Z",
        "tenant_id": "tenant",
        "pipeline": format!("tenant/mail/{REVISION}"),
        "step": "forward",
        "step_type": "forward",
        "resource_class": "cpu",
        "lineage": "server-proof",
        "payload": {"record":{"storage_path":"s3://lake/tenant/raw/file","tenant_id":"tenant"}}
    })
}

#[test]
fn command_decoder_enforces_the_frame_size_at_the_wire_boundary()
-> Result<(), Box<dyn Error>> {
    const ONE_MIB: usize = 1_048_576;
    let mut bytes = serde_json::to_vec(&wire())?;
    bytes.resize(ONE_MIB, b' ');
    let decoded = PipelineCommand::decode(&bytes)?;
    assert_eq!(
        decoded.event_id(),
        "51bfe5cd-5d50-4490-bb92-4ecfe01d0d83".parse::<Uuid>()?
    );

    bytes.push(b' ');
    assert!(matches!(
        PipelineCommand::decode(&bytes),
        Err(AdmissionError::InvalidCommand)
    ));

    Ok(())
}

#[test]
fn kafka_headers_have_exactly_one_valid_value_each()
-> Result<(), Box<dyn Error>> {
    let headers: [(&str, Option<&[u8]>); 4] = [
        ("GAladril-tenant-id", Some(b"tenant")),
        ("galadril-pipeline-id", Some(b"mail")),
        ("galadril-pipeline-revision", Some(REVISION.as_bytes())),
        ("traceparent", None),
    ];

    assert_eq!(
        parse_publication_headers(headers)?,
        PublicationId::new("tenant", "mail", REVISION)?
    );
    let extra: [(&str, Option<&[u8]>); 1] =
        [("galadril-TENANT-id", Some(b"tenant"))];
    assert_eq!(
        parse_publication_headers(headers.into_iter().chain(extra)),
        Err(AdmissionError::InvalidHeaders)
    );
    let missing: [(&str, Option<&[u8]>); 2] = [
        ("galadril-tenant-id", Some(b"tenant")),
        ("galadril-pipeline-id", Some(b"mail")),
    ];
    assert_eq!(
        parse_publication_headers(missing),
        Err(AdmissionError::InvalidHeaders)
    );

    Ok(())
}

#[test]
fn command_admission_requires_the_matching_tenant_revision_step_and_lane()
-> Result<(), Box<dyn Error>> {
    let snapshot = catalogue()?;
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire())?)?;
    let admitted = admit_command(&snapshot, &command, ResourceClass::Cpu)?;
    assert_eq!(admitted.step().id(), "forward");
    assert_eq!(admitted.publication().identity().revision_id(), REVISION);
    assert_eq!(
        admitted.command().storage_path(),
        Some("s3://lake/tenant/raw/file")
    );
    assert!(matches!(
        admit_command(&snapshot, &command, ResourceClass::Gpu),
        Err(AdmissionError::CommandRouteMismatch)
    ));

    for (field, value) in [
        ("tenant_id", json!("foreign")),
        (
            "pipeline",
            json!("tenant/mail/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
        ),
        ("step", json!("undeclared")),
        ("step_type", json!("resolve")),
        ("resource_class", json!("causal")),
        ("attempt", json!(1)),
        (
            "payload",
            json!({"record":{"tenant_id":"foreign","storage_path":"s3://lake/tenant/raw/file"}}),
        ),
    ] {
        let mut envelope = wire();
        let fields = envelope
            .as_object_mut()
            .ok_or("command envelope is not an object")?;
        fields.insert(field.to_owned(), value);
        let command = PipelineCommand::decode(&serde_json::to_vec(&envelope)?);
        if let Ok(command) = command {
            assert!(
                admit_command(&snapshot, &command, ResourceClass::Cpu)
                    .is_err()
            );
        } else {
            assert_eq!(field, "tenant_id");
        }
    }

    Ok(())
}

#[test]
fn source_admission_requires_exact_publication_tenant_and_topic()
-> Result<(), Box<dyn Error>> {
    let snapshot = catalogue()?;
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    assert_eq!(
        admit_source(&snapshot, &identity, "tenant", "mail", "raw")?
            .source()
            .entry_steps(),
        ["forward"]
    );
    for (tenant, source, topic) in [
        ("foreign", "mail", "raw"),
        ("tenant", "undeclared", "raw"),
        ("tenant", "mail", "raw.untrusted"),
    ] {
        assert!(
            admit_source(&snapshot, &identity, tenant, source, topic).is_err()
        );
    }
    Ok(())
}

#[test]
fn retry_preserves_proof_and_identity_without_sending_the_resumed_admission()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let definition = json!({
        "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline": [{"step":"forward","type":"forward","input_from":["mail"],
                      "params":{"retry_policy":{"max_retries":1}}}]
    });
    let runtime = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    let catalogue = PublicationCatalog::new([runtime])?;
    let mut command = PipelineCommand::decode(&serde_json::to_vec(&wire())?)?;
    command.install_admission("live".to_owned())?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Cpu)?;
    let now =
        DateTime::from_timestamp_millis(100).ok_or("invalid timestamp")?;
    let retry = admitted.retry(now).ok_or("missing retry")?;

    assert_eq!(retry.event_id(), command.event_id());
    assert_eq!(retry.lineage(), command.lineage());
    assert_eq!(retry.attempt(), 1);
    assert_eq!(retry.occurred_at(), now);
    assert!(retry.admission().is_none());
    assert!(
        admit_command(&catalogue, &retry, ResourceClass::Cpu)?
            .retry(now)
            .is_none()
    );
    Ok(())
}

#[test]
fn older_delivery_can_reissue_the_next_persisted_attempt()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let definition = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline":[{"step":"forward","type":"forward","input_from":["mail"],
                      "params":{"retry_policy":{"max_retries":3}}}]
    });
    let runtime = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    let catalogue = PublicationCatalog::new([runtime])?;
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire())?)?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Cpu)?;
    let now =
        DateTime::from_timestamp_millis(100).ok_or("invalid timestamp")?;
    let replay = admitted.retry_after(2, now).ok_or("missing replay")?;

    assert_eq!(replay.attempt(), 3);
    assert_eq!(replay.event_id(), command.event_id());
    assert!(
        admit_command(&catalogue, &replay, ResourceClass::Cpu)?
            .retry_after(2, now)
            .is_none()
    );
    assert!(admitted.retry_after(3, now).is_none());
    Ok(())
}
