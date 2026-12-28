//! Run the real LI journal, its Cedar and GOL reference consumer and the
//! Amarth adapter inside a single synchronous, synthetic transfer grant.
mod consumer;
mod provider;

use std::cell::Cell;

use consumer::{Cut, Outcome, Unavailable, condition};
use galadril_ontology::connection::Stage;
use li_core::CommitVersion;
use li_storage::MemoryKvBackend;
use li_storage::ledger::population::handoff::{
    Archive, BLOCK_BYTES, Hypotheses,
};
use li_storage::ledger::population::{Exchange, Journal};
use li_storage::ledger::proposals::Right;
use li_storage::postcard_adapter::serialize;

use crate::support::population::PopulationOwner;
use crate::support::{Test, consume_population};

fn plan(owner: &PopulationOwner) -> Test<String> {
    let variable = match owner.reviewed.manifest.operation.key() {
        "run" => "AMARTH_REGISTER_PLAN",
        "pair-run" => "AMARTH_PAIR_PLAN",
        _ => return Err("unreviewed protocol".into()),
    };
    Ok(std::env::var(variable)?)
}

fn cut(owner: &PopulationOwner) -> Test<Cut<'_>> {
    Ok(Cut {
        // Decode the SHA-256 pin verified by the test launcher as 32 bytes.
        protocol: *blake3::Hash::from_hex(plan(owner)?)?.as_bytes(),
        question: &owner.reviewed.manifest.question,
        valid_at: 1,
        known_at: CommitVersion::new(1),
        expected_revision: CommitVersion::new(1),
        expected_digest: owner.reviewed.digest()?,
    })
}

fn journal(
    owner: &PopulationOwner,
) -> Test<Journal<MemoryKvBackend, &PopulationOwner>> {
    let scope = owner.reviewed.manifest.generation.scope().clone();
    let mut store =
        Journal::open(MemoryKvBackend::new(), scope.clone(), owner)?;
    let v = store.commit(owner.reviewed.clone())?.version;
    assert_eq!(v, CommitVersion::new(1));
    Ok(Journal::open(store.into_backend(), scope, owner)?)
}

fn receive(
    owner: &PopulationOwner,
    view: Exchange<'_>,
    denied: Option<Stage>,
    corrupt: bool,
) -> Result<Hypotheses, Unavailable> {
    let sealed = Archive::seal(view).map_err(|_| Unavailable)?;
    let mut bytes = serialize(&view).map_err(|_| Unavailable)?;
    assert_eq!(
        bytes.len() > BLOCK_BYTES,
        owner.reviewed.manifest.observations.len() == 504
    );
    if corrupt {
        *bytes.last_mut().ok_or(Unavailable)? ^= 1;
    }
    consume_population(owner, &sealed, bytes.chunks(BLOCK_BYTES), denied)
        .map_err(|_| Unavailable)
}

#[test]
fn no_scientific_work_before_complete_authorized_transfer() -> Test {
    let owner = PopulationOwner::independent()?;
    let store = journal(&owner)?;
    let approved = cut(&owner)?;
    let calls = Cell::new(0);
    let probe = |at, denied, corrupt| {
        condition(
            &store,
            at,
            |view| receive(&owner, view, denied, corrupt),
            |_, _| {
                calls.set(calls.get() + 1);
                Ok(Outcome::Estimate(0.0))
            },
        )
    };
    for stage in [Stage::Read, Stage::Release] {
        assert!(probe(approved, Some(stage), false).is_err());
    }
    assert!(probe(approved, None, true).is_err());
    let mut wrong = approved;
    wrong.protocol = [0; 32];
    assert!(probe(wrong, None, false).is_err());
    wrong = approved;
    wrong.expected_digest = [0; 32];
    assert!(probe(wrong, None, false).is_err());
    assert!(
        probe(
            Cut {
                valid_at: 100,
                ..approved
            },
            None,
            false
        )
        .is_err()
    );
    assert!(
        probe(
            Cut {
                expected_revision: CommitVersion::new(2),
                ..approved
            },
            None,
            false
        )
        .is_err()
    );
    for right in [Right::Read, Right::Contribute, Right::Influence] {
        owner.gate.revoke(Some(right))?;
        assert!(probe(approved, None, false).is_err());
    }
    assert_eq!(calls.get(), 0);
    owner.gate.revoke(None)?;
    assert!(probe(approved, None, false).is_ok());
    assert_eq!(calls.get(), 128);
    Ok(())
}

#[test]
fn scientific_refusals_keep_mass_but_an_interruption_withholds_everything()
-> Test {
    let owner = PopulationOwner::independent()?;
    let store = journal(&owner)?;
    let mut visits = 0;
    let read = |view: Exchange<'_>| receive(&owner, view, None, false);
    let review = condition(&store, cut(&owner)?, read, |_, _| {
        visits += 1;
        // The fixture uses an exclusive transfer guard held through the last
        // draw.
        assert!(owner.gate.revoke(Some(Right::Read)).is_err());
        Ok(if visits % 3 == 0 {
            Outcome::NotIdentified
        } else {
            Outcome::Estimate(0.0)
        })
    })
    .map_err(|_| "unexpected refusal")?;
    assert_eq!(visits, 128);
    assert_eq!(review.missing(), (42, 128));
    for (ordinal, (_, mass, outcome)) in review.branches().enumerate() {
        assert_eq!(mass, 1.0 / 128.0);
        assert_eq!(
            matches!(outcome, Outcome::NotIdentified),
            ordinal % 3 == 2
        );
    }
    let mut calls = 0;
    let interrupted = condition(&store, cut(&owner)?, read, |_, _| {
        calls += 1;
        if calls == 128 {
            return Err(Unavailable);
        }
        Ok(Outcome::Estimate(0.0))
    });
    assert!(interrupted.is_err());
    assert_eq!(calls, 128);
    assert!(
        condition(&store, cut(&owner)?, read, |_, _| Ok(Outcome::Estimate(
            f64::NAN
        )))
        .is_err()
    );
    owner.gate.revoke(Some(Right::Read))?;
    assert!(
        condition(&store, cut(&owner)?, read, |_, _| Ok(Outcome::Estimate(
            0.0
        )))
        .is_err()
    );
    Ok(())
}

#[test]
fn condition_on_every_draw_without_feeding_effects_back() -> Test {
    let linked = exercise(PopulationOwner::independent()?)?;
    assert_eq!(linked, 0, "change to the original 504-record regression");
    Ok(())
}

#[test]
fn both_assignments_are_observed_in_the_independent_pair_control() -> Test {
    let linked = exercise(crate::support::pair::independent()?)?;
    assert!(
        (1..128).contains(&linked),
        "two-branch sensitivity unobserved"
    );
    Ok(())
}

fn exercise(owner: PopulationOwner) -> Test<usize> {
    let store = journal(&owner)?;
    let approved = cut(&owner)?;
    let mut provider = provider::Trial::default();
    let result = condition(
        &store,
        approved,
        |view| receive(&owner, view, None, false),
        |manifest, labels| provider.estimate(manifest, labels),
    )
    .map_err(|_| "study unavailable")?;
    assert_eq!(result.selection().valid_at, 1);
    assert_eq!(result.selection().protocol, approved.protocol);
    assert_eq!(result.selection().known_at, approved.known_at);
    assert_eq!(result.source().proposal(), &owner.reviewed);
    assert_eq!(result.source().revision(), approved.expected_revision);
    assert_eq!(result.missing(), (0, 128));
    assert_eq!(result.branches().len(), 128);
    let mut linked = 0;
    for ((labels, mass, outcome), original) in
        result.branches().zip(&owner.reviewed.report.worlds)
    {
        assert_eq!(labels, original);
        assert_eq!(mass, 1.0 / 128.0);
        let [a, b, ..] = labels else {
            return Err("invalid roster".into());
        };
        linked += usize::from(a == b);
        let reference = if a == b { 1.0 / 18.0 } else { -1.0 / 18.0 };
        let Outcome::Estimate(effect) = outcome else {
            return Err("missing effect".into());
        };
        assert!((effect - reference).abs() <= 1e-10);
    }
    let calls = usize::from(linked > 0) + usize::from(linked < 128);
    assert_eq!(provider.calls(), calls);
    assert_eq!(store.version()?, approved.expected_revision);
    let replay = store
        .as_of(approved.question, 1, approved.known_at)?
        .ok_or("replay")?;
    assert_eq!(replay.digest()?, approved.expected_digest);
    println!(
        "Amarth records={} protocol_sha256={} revision_blake3={} draws=128 linked={linked} separate={} calls={calls} both={} pooled=false",
        replay.manifest.observations.len(),
        plan(&owner)?,
        blake3::Hash::from(approved.expected_digest),
        128 - linked,
        calls == 2
    );
    Ok(linked)
}
