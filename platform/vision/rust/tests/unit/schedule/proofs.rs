//! Tests scoped proofs for scheduled commands.

use std::io::Cursor;
use std::num::NonZeroUsize;

use serde_json::{Value, json};

use super::*;

fn entry() -> Value {
    json!({
        "tenant_id": "tenant",
        "pipeline_id": "causes",
        "revision_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "step": "causal",
        "target": "entity:one",
        "scheduled_for": "2026-12-07T10:00:00+00:00",
        "command_id": "71838468-7c41-547a-a8a9-c17e82e77c2c",
        "storage_uri": "s3://lake/tenant/raw/signed",
        "lineage": "server-signed-opaque-proof"
    })
}

fn load(value: Value) -> Result<ScheduledProofFile, ScheduleError> {
    let source = Cursor::new(value.to_string().into_bytes());
    ScheduledProofFile::from_reader(
        source,
        "lake",
        NonZeroUsize::new(4096).ok_or(ScheduleError::ProofFile)?,
    )
}

#[test]
fn proof_manifest_matches_exact_command_target_and_instant()
-> Result<(), Box<dyn std::error::Error>> {
    let proofs = load(json!({"proofs":[entry()]}))?;
    let identity = PublicationId::new(
        "tenant",
        "causes",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let due: DateTime<Utc> = "2026-12-07T10:00:00Z".parse()?;
    let (_, command_id) =
        occurrence_ids(&identity, "causal", Some("entity:one"), due);

    assert!(
        proofs
            .find(&identity, "causal", Some("entity:one"), due, command_id)
            .is_some()
    );
    assert!(
        proofs
            .find(&identity, "causal", Some("entity:two"), due, command_id)
            .is_none()
    );
    assert!(
        proofs
            .find(
                &identity,
                "causal",
                Some("entity:one"),
                due + chrono::TimeDelta::hours(1),
                command_id
            )
            .is_none()
    );
    assert!(
        proofs
            .find(&identity, "other-step", Some("entity:one"), due, command_id)
            .is_none()
    );
    Ok(())
}

#[tokio::test]
async fn missing_proof_cannot_be_reported_as_a_confirmed_denial()
-> Result<(), Box<dyn std::error::Error>> {
    let proofs = load(json!({"proofs":[entry()]}))?;
    let identity = PublicationId::new(
        "tenant",
        "causes",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let scheduled_for: DateTime<Utc> = "2026-12-07T11:00:00Z".parse()?;
    let (correlation_id, event_id) =
        occurrence_ids(&identity, "causal", Some("entity:one"), scheduled_for);
    let occurrence = ScheduledOccurrence {
        identity: &identity,
        step: "causal",
        target: Some("entity:one"),
        scheduled_for,
        correlation_id,
        event_id,
    };
    assert!(matches!(
        proofs.admission(&occurrence).await,
        Err(ScheduleError::AuthorizationUnavailable)
    ));
    Ok(())
}

#[test]
fn accepts_only_bounded_unique_proofs_for_the_trusted_source_bucket()
-> Result<(), Box<dyn std::error::Error>> {
    for (field, invalid) in [
        ("storage_uri", json!("s3://other/tenant/raw/signed")),
        ("storage_uri", json!("s3://lake/other/raw/signed")),
        ("scheduled_for", json!("2026-12-07T11:00:00+00:00")),
        ("tenant_id", json!("foreign")),
        ("target", json!("entity:two")),
        ("command_id", json!("71838468-7c41-547a-a8a9-c17e82e77c2d")),
        ("lineage", json!("")),
    ] {
        let mut changed = entry();
        changed
            .as_object_mut()
            .ok_or("invalid fixture")?
            .insert(field.to_owned(), invalid);
        assert!(matches!(
            load(json!({"proofs":[changed]})),
            Err(ScheduleError::ProofFile)
        ));
    }

    assert!(matches!(
        load(json!({"proofs":[entry(), entry()]})),
        Err(ScheduleError::ProofFile)
    ));
    let max = NonZeroUsize::new(2).ok_or("invalid fixture limit")?;
    assert!(matches!(
        ScheduledProofFile::from_reader(Cursor::new(b"{    }"), "lake", max),
        Err(ScheduleError::ProofFile)
    ));
    Ok(())
}
