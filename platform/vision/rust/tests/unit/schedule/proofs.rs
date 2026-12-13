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

fn load(value: &Value) -> Result<ScheduledProofFile, ScheduleError> {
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
    let proofs = load(&json!({"proofs":[entry()]}))?;
    let identity = PublicationId::new(
        "tenant",
        "causes",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let due: DateTime<Utc> = "2026-12-07T10:00:00Z".parse()?;
    let (_, command_id) =
        occurrence_ids(&identity, "causal", Some("entity:one"), due);

    let step = StepId::try_from("causal".to_owned())?;
    let other_step = StepId::try_from("other-step".to_owned())?;
    let target = TargetId::parse("entity:one".into())?;
    let other_target = TargetId::parse("entity:two".into())?;
    let instant = ScheduledInstant::parse(due)?;
    let later = ScheduledInstant::parse(due + chrono::TimeDelta::hours(1))?;
    let command = command_id.into();

    assert!(
        proofs
            .find(&identity, &step, Some(&target), instant, command)
            .is_some()
    );
    assert!(
        proofs
            .find(&identity, &step, Some(&other_target), instant, command)
            .is_none()
    );
    assert!(
        proofs
            .find(&identity, &step, Some(&target), later, command)
            .is_none()
    );
    assert!(
        proofs
            .find(&identity, &other_step, Some(&target), instant, command)
            .is_none()
    );
    Ok(())
}

#[tokio::test]
async fn missing_proof_cannot_be_reported_as_a_confirmed_denial()
-> Result<(), Box<dyn std::error::Error>> {
    let proofs = load(&json!({"proofs":[entry()]}))?;
    let identity = PublicationId::new(
        "tenant",
        "causes",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let scheduled_for: DateTime<Utc> = "2026-12-07T11:00:00Z".parse()?;
    let step = StepId::try_from("causal".to_owned())?;
    let target = TargetId::parse("entity:one".into())?;
    let occurrence = ScheduledOccurrence::fixture(
        &identity,
        &step,
        Some(&target),
        ScheduledInstant::parse(scheduled_for)?,
    );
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
        ("target", json!("-")),
        ("scheduled_for", json!("2026-12-07T10:00:00.001Z")),
        ("command_id", json!("71838468-7c41-547a-a8a9-c17e82e77c2d")),
        ("lineage", json!("")),
    ] {
        let mut changed = entry();
        changed
            .as_object_mut()
            .ok_or("invalid fixture")?
            .insert(field.to_owned(), invalid);
        assert!(matches!(
            load(&json!({"proofs":[changed]})),
            Err(ScheduleError::ProofFile)
        ));
    }

    assert!(matches!(
        load(&json!({"proofs":[entry(), entry()]})),
        Err(ScheduleError::ProofFile)
    ));
    let max = NonZeroUsize::new(2).ok_or("invalid fixture limit")?;
    assert!(matches!(
        ScheduledProofFile::from_reader(Cursor::new(b"{    }"), "lake", max),
        Err(ScheduleError::ProofFile)
    ));
    Ok(())
}
