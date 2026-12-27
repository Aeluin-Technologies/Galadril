//! Deterministic contract checks over synthetic inputs only.

use galadril_ontology::archive::{ArchivePin, ArchiveReader};
use galadril_ontology::instance;
use galadril_ontology::knowledge::{ObservationRecord, Revision};
use galadril_ontology::validation::Contract;
use serde_json::json;

use super::records::{
    clock_body, clock_schema, observation_body, revision_body,
};
use super::security::{computation, dependency, manifest, route};
use super::{
    Classification, Flow, Result, closed_profile, compile_archive,
    compile_standard, operations, run_baseline, standard_project,
};
use galadril_ontology::knowledge::{
    Cut, Gate, Partition, RecordedAt, ValidAt,
};

#[test]
fn standard_actions_require_authorities_and_replay_exactly() -> Result<()> {
    let project = standard_project()?;
    let profile = closed_profile()?;
    let mut missing = profile;
    missing.relationship = None;
    missing.cedar = None;
    assert!(compile_archive(&project, &missing).is_err());
    let owner = operations()?.reference("EvidenceRevision".parse()?);
    assert!(Contract::local_invariants(&project, &owner).is_err());
    let first = compile_standard()?;
    let second = compile_standard()?;
    assert_eq!(first.pin(), second.pin());
    assert!(first.bytes() == second.bytes());
    assert!(ArchiveReader::open(first.bytes(), ArchivePin([0; 32])).is_err());
    Ok(())
}

#[test]
fn exact_wire_clocks_preserve_signed_microseconds() -> Result<()> {
    let schema = clock_schema()?;
    for observed in [
        i64::MIN,
        -9_007_199_254_740_993,
        -1,
        0,
        1,
        9_007_199_254_740_993,
        i64::MAX,
    ] {
        let body = clock_body(observed)?;
        instance::validate(&body, &schema.0, &schema.1)?;
        assert_eq!(
            body.fields.get("observedMicros"),
            Some(&json!(observed.to_string()))
        );
    }
    let mut body = clock_body(1)?;
    for invalid in [
        json!("01"),
        json!("+1"),
        json!("-0"),
        json!("9223372036854775808"),
        json!(1),
    ] {
        body.fields.insert("observedMicros".into(), invalid);
        assert!(instance::validate(&body, &schema.0, &schema.1).is_err());
    }
    let mut reversed = clock_body(1)?;
    reversed.fields.insert("knownMicros".into(), json!("0"));
    assert!(matches!(
        instance::validate(&reversed, &schema.0, &schema.1),
        Err(galadril_ontology::validation::Error::Violation)
    ));
    Ok(())
}

#[test]
fn operational_decoders_reject_loss_and_unearned_support() -> Result<()> {
    let body = revision_body(1, "Hypothesis", "Hypothesis", None)?;
    assert_eq!(Revision::decode(&body)?.statement().id().get(), u64::MAX);
    for (field, invalid) in [
        ("statementId", json!("0")),
        ("statementId", json!(u64::MAX)),
        ("revision", json!("4097")),
        ("basis", json!("Assertion")),
        ("attitude", json!("Support")),
        ("replaces", json!("1")),
        ("producedMicros", json!(i64::MAX.to_string())),
        ("endMicros", json!(i64::MIN.to_string())),
    ] {
        let mut bad = body.clone();
        bad.fields.insert(field.into(), invalid);
        assert!(Revision::decode(&bad).is_err(), "{field}");
    }
    let mut observation = observation_body()?;
    ObservationRecord::decode(&observation)?;
    observation.fields.insert("denominator".into(), json!("0"));
    assert!(ObservationRecord::decode(&observation).is_err());
    Ok(())
}

#[test]
fn complete_replay_keeps_opposition_and_retired_dependencies() -> Result<()> {
    run_baseline()?;
    Ok(())
}

#[test]
fn incomplete_and_mixed_partitions_never_return_unknown() -> Result<()> {
    let partition = Partition::new([1; 32], [2; 32])?;
    let foreign = Partition::new([9; 32], [2; 32])?;
    let mut history = manifest(partition)?;
    let first = Revision::decode(&revision_body(
        1,
        "Hypothesis",
        "Hypothesis",
        None,
    )?)?;
    assert!(
        history
            .append_revision(&first, dependency(foreign, 1)?)
            .is_err()
    );
    let skipped =
        Revision::decode(&revision_body(2, "Assertion", "Support", None)?)?;
    assert!(
        history
            .append_revision(&skipped, dependency(partition, 2)?)
            .is_err()
    );
    history.append_revision(&first, dependency(partition, 1)?)?;
    assert!(
        history
            .append_revision(&first, dependency(partition, 1)?)
            .is_err()
    );
    let query = dependency(partition, 6)?;
    let gate = Gate {
        control: &query,
        sink: &Flow::new(Classification::Restricted),
        route: &route()?,
    };
    let mut context = computation()?;
    assert!(
        history
            .assess(
                &gate,
                &mut context,
                Cut::at(RecordedAt(0)),
                ValidAt(1),
                |_, _| Some(partition)
            )
            .is_err()
    );
    assert!(context.current_label().is_err());
    Ok(())
}
