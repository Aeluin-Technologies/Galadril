//! Exercise the public D1, D2 and D3 interfaces together. Only the admission
//! and release boundaries are simulated. No service is contacted.
use std::collections::{BTreeMap, BTreeSet};

use eskg_associative::{
    Channel, Contribution, Index, Link, Profile, Relation, Segment, Status,
    recall,
};
use eskg_core::{
    Cancellation, Error, Extent, Influence, InfluenceKind, Key, Kind, Record,
    Ref, Snapshot,
};
use eskg_maintenance::{
    Cut, Dependencies, Owner, Projection, Subscription, Work,
};

mod fixture;
use fixture::*;

#[test]
fn corrected_passage_changes_ranking_and_both_windows_exactly_as_cold_replay()
-> Result<(), Error> {
    let before = Corpus::new(1, "initial")?;
    let after = Corpus::new(2, "initial")?;
    let index = before.build()?;
    let initial = before.run(&index, profile())?;
    let first = initial.admit();
    let mut view = Projection::build(initial.cut()?, &first)?;
    assert_eq!(
        view.output(&first)?.ranked.first(),
        Some(&(&before.moved, 0.75_f64.to_bits()))
    );
    let key = Key::new("correction")?;
    let delta = before.graph.changes_to(&after.graph, key.clone())?;
    assert_eq!(delta.changes().len(), 1);
    let next =
        index.advance(&after.graph, &delta, &[after.replacement()], &Live)?;
    let rebuilt = after.build()?;
    assert_eq!(next, rebuilt);
    let changed = after.run(&next, profile())?;
    let cold = after.run(&rebuilt, profile())?;
    let owner = changed.admit();
    let plan = view.apply(key, changed.cut()?, &owner)?;
    assert!(!plan.rebuild_required());
    assert_eq!(
        plan.operations(),
        &BTreeSet::from([InfluenceKind::Associative])
    );
    assert_eq!(
        plan.dirty(),
        &BTreeSet::from([
            before.moved.clone(),
            after.moved.clone(),
            before.run_id.clone(),
            after.run_id.clone(),
            pin("early")?,
            pin("late")?
        ])
    );
    let replay = Projection::build(cold.cut()?, &cold.admit())?;
    assert_eq!(view.output(&owner)?, replay.output(&cold.admit())?);
    let result = view.output(&owner)?;
    assert_eq!(
        result.ranked.first(),
        Some(&(&after.fixed, 1_f64.to_bits()))
    );
    assert_eq!(result.counts.get(&pin("early")?), Some(&0));
    assert_eq!(result.counts.get(&pin("late")?), Some(&1));
    assert_eq!(result.counts.get(&pin("stable")?), Some(&1));
    assert_eq!(result.run, &after.run_id);
    assert_eq!(result.status, Status::Empirical);
    assert!(result.influences.iter().any(|e| e.input == after.moved));
    Ok(())
}

#[test]
fn revoking_the_losing_competitor_blocks_reuse_and_regrant_requires_a_fresh_cut()
-> Result<(), Error> {
    let old = Corpus::new(1, "initial")?;
    let prior = old.run(&old.build()?, profile())?;
    let mut owner = prior.admit();
    let mut view = Projection::build(prior.cut()?, &owner)?;
    let after = Corpus::new(2, "initial")?;
    let staged = after.run(&after.build()?, profile())?;
    owner.revoked = Some(old.fixed.clone());
    assert_eq!(view.output(&owner).err(), Some(Error::Denied));
    let mut stale = staged.admit();
    stale.revoked = Some(old.fixed.clone());
    assert_eq!(
        view.apply(Key::new("update")?, staged.cut()?, &stale).err(),
        Some(Error::Denied)
    );

    let regranted = Corpus::new(2, "regranted")?;
    let fresh = regranted.run(&regranted.build()?, profile())?;
    let allowed = fresh.admit();
    assert_eq!(
        view.apply(Key::new("update")?, fresh.cut()?, &allowed)
            .err(),
        Some(Error::Scope)
    );
    drop(view);
    let restored = Projection::build(fresh.cut()?, &allowed)?;
    assert_eq!(restored.output(&allowed)?.ranked, staged.ranked);
    assert_eq!(restored.output(&allowed)?.trace, staged.trace);
    Ok(())
}

#[test]
fn missing_discarded_hit_or_empty_window_cannot_be_published()
-> Result<(), Error> {
    let source = Corpus::new(1, "initial")?;
    let report = source.run(&source.build()?, profile())?;
    let owner = report.admit();
    for omitted in [source.fixed.clone(), pin("late")?] {
        let edges = report
            .influences
            .iter()
            .filter(|e| e.input != omitted)
            .cloned();
        let cut = source.cut(edges)?;
        assert_eq!(
            Projection::build(cut, &owner).err(),
            Some(Error::Unavailable)
        );
    }
    Ok(())
}

#[test]
fn exact_document_item_and_iteration_budgets_are_enforced() -> Result<(), Error>
{
    let source = Corpus::new(1, "initial")?;
    let index = source.build()?;
    assert_eq!(source.build_with(5).err(), Some(Error::Budget));
    let baseline = source.run(&index, profile())?;
    assert_eq!(baseline.step, 1);
    assert_eq!(baseline.residual, Some(0_u64));
    for config in [
        Profile {
            max_items: 9,
            ..profile()
        },
        Profile {
            max_work: 7,
            ..profile()
        },
    ] {
        assert_eq!(source.run(&index, config).err(), Some(Error::Budget));
    }
    Ok(())
}

struct EmptyReads;
impl Cancellation for EmptyReads {
    fn cancelled(&self) -> bool {
        false
    }
}
impl Owner for EmptyReads {
    type Output = usize;

    fn readmit(&self, _old: Option<&Cut>, next: &Cut) -> Result<(), Error> {
        if next.snapshot().scope().as_str() != "empty" {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        if work.counts.values().any(|count| *count != 0) {
            return Err(Error::Conflict);
        }
        Ok(work.counts.len())
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        if *value != next.snapshot().selectors().len() {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

fn empty_recall(windows: usize) -> Result<Cut, Error> {
    let mut records = Vec::new();
    for n in 0..1024 {
        records.push(Record {
            reference: Ref::new(
                "tenant",
                "installation",
                Kind::Passage,
                &n.to_string(),
                "1",
            )?,
            extent: Extent::Point(0),
        });
    }
    let mut reads = Vec::new();
    for n in 0..windows {
        reads.push(Subscription::new(
            pin(&n.to_string())?,
            "installation",
            Kind::Passage,
            Extent::Point(1),
        )?);
    }
    let graph = Snapshot::new(
        "tenant",
        Key::new("empty")?,
        Key::new("no-seeds")?,
        1,
        1,
        records,
        reads.iter().map(|r| r.selector().clone()).collect(),
    )?;
    let run = Ref::new("tenant", "installation", Kind::Run, "empty", "1")?;
    let limits = Profile {
        max_items: 1024 + windows,
        max_work: 0,
        ..profile()
    };
    let result = recall(&graph, &[], &[], &run, limits, &Live)?;
    assert_eq!(result.status, Status::NoSeeds);
    assert_eq!(result.influences.len(), limits.max_items);
    let index = Dependencies::new(result.influences, reads)?;
    Cut::with_runs(graph, index, [run])
}

#[test]
fn abstaining_recall_still_charges_every_empty_selector_comparison()
-> Result<(), Error> {
    assert_eq!(eskg_maintenance::SCAN_LIMIT, 1024 * 1024);
    let at_limit = Projection::build(empty_recall(1024)?, &EmptyReads)?;
    assert_eq!(*at_limit.output(&EmptyReads)?, 1024);
    assert_eq!(
        Projection::build(empty_recall(1025)?, &EmptyReads).err(),
        Some(Error::Budget)
    );
    Ok(())
}

#[test]
fn matching_omissions_in_both_report_and_cut_still_fail_admission()
-> Result<(), Error> {
    for frontier in [1, 2] {
        let source = Corpus::new(frontier, "initial")?;
        let report = source.run(&source.build()?, profile())?;
        let winner = if frontier == 1 {
            &source.moved
        } else {
            &source.fixed
        };
        assert_eq!(report.ranked.first().map(|(row, _)| *row), Some(winner));
        for omitted in [
            &source.moved,
            &source.fixed,
            &pin("early")?,
            &pin("late")?,
            &pin("stable")?,
        ] {
            let mut corrupted = report.clone();
            corrupted.influences.retain(|edge| &edge.input != omitted);
            assert_eq!(corrupted.influences.len(), 4);
            assert_eq!(
                Projection::build(corrupted.cut()?, &corrupted.admit()).err(),
                Some(Error::Unavailable)
            );
        }
    }
    Ok(())
}

#[test]
fn a_changed_score_with_all_passage_keys_intact_fails_verification()
-> Result<(), Error> {
    let source = Corpus::new(1, "initial")?;
    let mut report = source.run(&source.build()?, profile())?;
    report.ranked.first_mut().ok_or(Error::Unavailable)?.1 ^= 1;
    assert_eq!(
        Projection::build(report.cut()?, &report.admit()).err(),
        Some(Error::Unavailable)
    );
    Ok(())
}

#[test]
fn a_changed_count_with_all_selector_keys_intact_fails_verification()
-> Result<(), Error> {
    for frontier in [1, 2] {
        let source = Corpus::new(frontier, "initial")?;
        let report = source.run(&source.build()?, profile())?;
        let owner = report.admit();
        let view = Projection::build(report.cut()?, &owner)?;
        for name in ["early", "late", "stable"] {
            let mut corrupted = view.output(&owner)?.clone();
            *corrupted
                .counts
                .get_mut(&pin(name)?)
                .ok_or(Error::Unavailable)? ^= 1;
            assert_eq!(
                owner.verify(&report.cut()?, &corrupted),
                Err(Error::Unavailable)
            );
        }
    }
    Ok(())
}

mod withdrawal;
