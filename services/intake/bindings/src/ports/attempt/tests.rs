//! Exhaust the permitted transitions independently of network availability.

use galadril_ingestion_bronze::domain::ports::{
    AuthzHints, ObjectMetadata, PipelineIdentity,
};
use galadril_ingestion_delivery::DeliveryKey;
use serde_json::json;

use super::*;
use crate::ports::Notification;

fn inspected() -> Result<Attempt> {
    let payload = json!({"Records": [{
        "eventName": "s3:ObjectCreated:Copy",
        "s3": {"bucket": {"name": "lake"}, "object": {"key": "lab/raw/a"}}
    }]});
    let bytes = serde_json::to_vec(&payload)?;
    let event = Notification::decode(&bytes)?.take(0)?;
    let metadata = ObjectMetadata {
        sha256: "a".repeat(64),
        size: 17,
        e_tag: "\"v1\"".into(),
        content_type: Some("text/plain".into()),
        authorization: AuthzHints {
            tenant: Some("lab".into()),
            viewers: Vec::new(),
            owner: Some("alex".into()),
            source_principal: Some("service:gateway".into()),
            permission: Some("ingest".into()),
            resource: Some("raw:lab/raw/a".into()),
            authentication_provenance: Some("issuer".into()),
            delegation_id: Some("delegation".into()),
            gol_admission: Some("original".into()),
        },
    };
    Ok(Attempt::new(Evidence::bind(event, metadata)?))
}

fn binding() -> Result<Binding> {
    Ok(serde_json::from_value(json!({
        "tenant": "lab",
        "ontology_id": "lab.samples",
        "symbol_key": "lab.samples::Sample",
        "generation": "902bc87324ef4c28912f48eb5480cd0d",
        "source_revision": "a".repeat(64),
        "block_id": "process",
        "fingerprint": "b".repeat(64)
    }))?)
}

fn grant() -> DeliveryPermit {
    DeliveryPermit {
        pipeline_id: "mail".into(),
        revision_id: "r1".into(),
        source_id: "input".into(),
        gol_admission: "renewed".into(),
    }
}

fn resolved() -> Result<Stage> {
    Ok(Stage::Resolved(Box::new(ResolvedRoute {
        identity: PipelineIdentity::new("lab", "mail", "r1")?,
        source_id: "input".into(),
        topic: "raw".into(),
        schema_path: Some("mail.avsc".into()),
        published_schema: None,
        parser: "text".into(),
        source_kind: "test".into(),
        sensor_id: None,
        sensor_type: None,
        device_id: None,
    })))
}

fn only(attempt: &Attempt, allowed: Option<PermitPhase>) {
    for phase in [
        PermitPhase::Read,
        PermitPhase::Publish,
        PermitPhase::Published,
        PermitPhase::Rejected,
    ] {
        let expected = attempt.expected(phase);
        assert_eq!(expected.is_ok(), allowed == Some(phase), "{phase:?}");
        if let Ok(pin) = expected {
            assert_eq!(pin.is_none(), phase == PermitPhase::Read);
        }
    }
}

#[test]
fn missing_writer_cannot_advance_or_reject_an_object() -> Result<()> {
    for path in [None, Some("  ".into())] {
        let mut attempt = inspected()?;
        attempt.accept(
            PermitPhase::Read,
            "lab".into(),
            grant(),
            binding()?,
        )?;
        let Stage::Resolved(mut route) = resolved()? else {
            anyhow::bail!("missing fixture")
        };
        route.schema_path = path;
        attempt.stage = Stage::Resolved(route);
        assert!(attempt.route().is_err());
        only(&attempt, None);
        assert!(attempt.batch().is_err());
    }
    Ok(())
}

#[test]
fn only_invalid_content_allows_rejection() -> Result<()> {
    let mut attempt = inspected()?;
    let mut bad = grant();
    bad.gol_admission.clear();
    let phase = PermitPhase::Read;
    let invalid = attempt.accept(phase, "lab".into(), bad, binding()?);
    assert!(invalid.is_err());
    only(&attempt, Some(phase));
    attempt.accept(phase, "lab".into(), grant(), binding()?)?;
    only(&attempt, None);
    assert!(attempt.record(Ok(Vec::new())).is_err());
    attempt.stage = resolved()?;
    assert!(attempt.record(Err(anyhow::anyhow!("timeout"))).is_err());
    only(&attempt, None);
    assert!(attempt.record(Err(InvalidRecord.into())).is_err());
    only(&attempt, Some(PermitPhase::Rejected));
    assert!(attempt.batch().is_err());
    attempt.read = None;
    only(&attempt, None);
    Ok(())
}

#[test]
fn only_matching_grants_release_the_prepared_batch() -> Result<()> {
    let mut attempt = inspected()?;
    let signer = DeliveryKey::from_bytes(&[47; 32]);
    let phase = PermitPhase::Read;
    let pin = attempt.accept(phase, "lab".into(), grant(), binding()?)?;
    assert_eq!(pin.tenant, "lab");
    attempt.stage = resolved()?;
    let frames = vec![("observation".into(), vec![1])];
    assert_eq!(attempt.record(Ok(frames))?, 1);
    let phase = PermitPhase::Publish;
    only(&attempt, Some(phase));
    let changes: [fn(&mut DeliveryPermit); 3] = [
        |p| p.pipeline_id.push('x'),
        |p| p.source_id.push('x'),
        |p| p.revision_id.push('x'),
    ];
    for change in changes {
        let mut bad = grant();
        change(&mut bad);
        let result = attempt.accept(phase, "lab".into(), bad, binding()?);
        assert!(result.is_err());
        assert!(attempt.batch()?.sign(&signer).is_err());
    }
    attempt.accept(phase, "lab".into(), grant(), binding()?)?;
    let frame = attempt.batch()?.sign(&signer)?;
    assert_eq!(frame.key, "observation");
    only(&attempt, Some(PermitPhase::Published));
    Ok(())
}
