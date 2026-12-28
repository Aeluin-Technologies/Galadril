//! Explicit obligations for an offline synthetic partition.

use std::collections::BTreeSet;
use std::num::NonZeroU32;

use galadril_ontology::Classification;
use galadril_ontology::authorization::{Clearance, Computation, Flow};
use galadril_ontology::connection::{Connection, Stage};
use galadril_ontology::knowledge::{
    Cut, Dependency, Gate, Partition, RecordedAt, Revision, SecuredHistory,
    Status, ValidAt,
};
use serde_json::json;

use super::Result;
use super::records::{RECORDED, revision_body};

pub(super) fn dependency(partition: Partition, key: u8) -> Result<Dependency> {
    // The withdrawn contribution is the only restricted row.
    let class = if key == 2 {
        Classification::Restricted
    } else {
        Classification::Public
    };
    Ok(Dependency::new(partition, [key; 32], Flow::new(class))?)
}

pub(super) fn manifest(partition: Partition) -> Result<SecuredHistory> {
    let body = serde_json::from_value(json!({"fields": {
        "modelModule": "fixture.model", "modelVersion": "1.0.0", "modelName": "Length",
        "statementId": u64::MAX.to_string(), "revisionCount": "4", "commitment": "02".repeat(32)
    }}))?;
    Ok(SecuredHistory::from_manifest(
        &body,
        dependency(partition, 5)?,
    )?)
}

pub(super) fn computation() -> Result<Computation> {
    Ok(Computation::from_inputs(
        Clearance::new(Classification::Restricted),
        Flow::new(Classification::Public),
    )?)
}

pub(super) fn route() -> Result<Connection> {
    Ok(Connection {
        purpose: "Review".parse()?,
        destination: "Internal".parse()?,
    })
}

pub(super) fn check_history() -> Result<()> {
    let partition = Partition::new([1; 32], [2; 32])?;
    let mut history = manifest(partition)?;
    for (index, basis, attitude, prior) in [
        (1_u8, "Hypothesis", "Hypothesis", None),
        (2, "Assertion", "Support", None),
        (3, "Assertion", "Refute", None),
        (4, "Retraction", "Withdraw", Some(2)),
    ] {
        let body = revision_body(u32::from(index), basis, attitude, prior)?;
        let revision = Revision::decode(&body)?;
        history.append_revision(&revision, dependency(partition, index)?)?;
    }
    let control = dependency(partition, 6)?;
    let gate = Gate {
        control: &control,
        sink: &Flow::new(Classification::Restricted),
        route: &route()?,
    };
    check_witnesses(&history, &gate, partition)?;
    check_denials(&history, &gate, partition)
}

fn check_witnesses(
    history: &SecuredHistory,
    gate: &Gate<'_>,
    partition: Partition,
) -> Result<()> {
    let obligations: BTreeSet<_> = (1_u8..=6).map(|id| [id; 32]).collect();
    let at = RecordedAt(RECORDED);
    let through = |n: u32| -> Result<Cut> {
        Ok(Cut::through(at, NonZeroU32::try_from(n)?))
    };
    let start = ValidAt(i64::MIN);
    for (cut, when, status, positive, negative, candidates) in [
        (
            Cut::at(RecordedAt(RECORDED - 1)),
            start,
            Status::Unknown,
            &[][..],
            &[][..],
            &[][..],
        ),
        (through(1)?, start, Status::Unknown, &[], &[], &[1]),
        (through(2)?, start, Status::Supported, &[2], &[], &[1]),
        (through(3)?, start, Status::Conflicting, &[2], &[3], &[1]),
        (Cut::at(at), start, Status::Refuted, &[], &[3], &[1]),
        (
            Cut::at(at),
            ValidAt(i64::MAX),
            Status::Unknown,
            &[],
            &[],
            &[],
        ),
    ] {
        let mut stages = Vec::new();
        let reviewed = history.assess(
            gate,
            &mut computation()?,
            cut,
            when,
            |stage, seen| {
                stages.push(stage);
                (seen == &obligations).then_some(partition)
            },
        )?;
        let answer = reviewed.value();
        if stages != [Stage::Read, Stage::Release] ||
            reviewed.obligations() != &obligations ||
            reviewed.label().classification != Classification::Restricted ||
            answer.status() != status ||
            answer.supports() != positive ||
            answer.refutations() != negative ||
            answer.hypotheses() != candidates
        {
            return Err(
                "history assessment or decision dependencies changed".into()
            );
        }
    }
    Ok(())
}

fn check_denials(
    history: &SecuredHistory,
    gate: &Gate<'_>,
    partition: Partition,
) -> Result<()> {
    let foreign = Partition::new([9; 32], [2; 32])?;
    let stale = Partition::new([1; 32], [9; 32])?;
    let final_cut = Cut::at(RecordedAt(RECORDED));
    for (read, release) in [
        (None, Some(partition)),
        (Some(partition), None),
        (Some(foreign), Some(partition)),
        (Some(partition), Some(stale)),
    ] {
        let mut context = computation()?;
        let denied = history.assess(
            gate,
            &mut context,
            final_cut,
            ValidAt(1),
            |stage, _| match stage {
                Stage::Read => read,
                Stage::Release => release,
            },
        );
        if denied.is_ok() || context.current_label().is_ok() {
            return Err("denied decision did not poison computation".into());
        }
    }
    let mut forbidden = Flow::new(Classification::Restricted);
    forbidden.purposes = Some(BTreeSet::new());
    for sink in [Flow::new(Classification::Public), forbidden] {
        let blocked = Gate {
            control: gate.control,
            route: gate.route,
            sink: &sink,
        };
        let mut context = computation()?;
        if history
            .assess(&blocked, &mut context, final_cut, ValidAt(1), |_, _| {
                Some(partition)
            })
            .is_ok() ||
            context.current_label().is_ok()
        {
            return Err("sink did not retain retired restrictions".into());
        }
    }
    Ok(())
}
