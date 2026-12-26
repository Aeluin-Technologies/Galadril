//! Reconstruct a run's influence roster exclusively from maintenance edits.
use eskg_maintenance::InputChange;

use super::*;

#[derive(Default, Debug, Clone, PartialEq)]
struct Roster {
    edges: BTreeSet<Influence>,
    counts: BTreeMap<Ref, u64>,
}

struct Replay;
impl Cancellation for Replay {
    fn cancelled(&self) -> bool {
        false
    }
}

impl Owner for Replay {
    type Output = Roster;

    fn readmit(&self, old: Option<&Cut>, next: &Cut) -> Result<(), Error> {
        for cut in old.into_iter().chain([next]) {
            if cut.snapshot().scope().as_str() != "initial" ||
                cut.runs().len() != 1
            {
                return Err(Error::Scope);
            }
        }
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        let mut result = work.previous.cloned().unwrap_or_default();
        for consumer in work.dirty {
            for edit in work.input_changes(consumer) {
                let changed = match edit {
                    InputChange::Removed(edge) => result.edges.remove(edge),
                    InputChange::Added(edge) => {
                        result.edges.insert(edge.clone())
                    },
                };
                if !changed {
                    return Err(Error::Conflict);
                }
            }
        }
        result.counts.clone_from(work.counts);
        Ok(result)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        let run = next.runs().first().ok_or(Error::Unavailable)?;
        let expected = required_inputs(next.snapshot(), run)?;
        if value.edges != BTreeSet::from_iter(expected) {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

#[test]
fn correction_then_full_withdrawal_keeps_only_the_three_negative_reads()
-> Result<(), Error> {
    let a = Corpus::new(1, "initial")?;
    let b = Corpus::new(2, "initial")?;
    let initial = a.build()?;
    let old = a.run(&initial, profile())?;
    let mut view = Projection::build(old.cut()?, &Replay)?;

    let delta = a.graph.changes_to(&b.graph, Key::new("move")?)?;
    let repaired =
        initial.advance(&b.graph, &delta, &[b.replacement()], &Live)?;
    let next = b.run(&repaired, profile())?;
    view.apply(delta.key().clone(), next.cut()?, &Replay)?;
    let cold = b.run(&b.build()?, profile())?;
    let replay = Projection::build(cold.cut()?, &Replay)?;
    assert_eq!(view.output(&Replay)?, replay.output(&Replay)?);

    let empty = Snapshot::new(
        "tenant",
        b.graph.scope().clone(),
        b.graph.profile().clone(),
        3,
        3,
        vec![],
        b.graph.selectors().to_vec(),
    )?;
    let removal = b.graph.changes_to(&empty, Key::new("withdraw")?)?;
    assert_eq!(removal.changes().len(), 2);
    assert!(
        removal
            .changes()
            .iter()
            .all(|change| change.before.is_some() && change.after.is_none())
    );
    let updated = repaired.advance(&empty, &removal, &[], &Live)?;
    let rebuilt = Index::build(&empty, &[], 1, 6, &Live)?;
    assert_eq!(updated, rebuilt);
    let slot = Ref::new("tenant", "installation", Kind::Run, "initial", "3")?;
    let prior = next.cut()?;
    let abstain = |index: &Index<'_>| -> Result<Cut, Error> {
        let hits = index.distances(&[0.], &Live)?;
        assert!(hits.is_empty());
        let channels = [Channel {
            hits: &hits,
            coefficient: 1.,
            cap: 1,
            offset: 1.,
        }];
        let result = recall(
            &empty,
            &[],
            &channels,
            &slot,
            Profile {
                max_items: 4,
                max_work: 0,
                ..profile()
            },
            &Live,
        )?;
        assert_eq!(result.status, Status::NoSeeds);
        assert!(result.passages().next().is_none());
        let index = Dependencies::new(
            result.influences,
            prior.dependencies().subscriptions().cloned(),
        )?;
        Cut::with_runs(empty.clone(), index, [slot.clone()])
    };
    view.apply(removal.key().clone(), abstain(&updated)?, &Replay)?;
    let restored = Projection::build(abstain(&rebuilt)?, &Replay)?;
    let result = view.output(&Replay)?;
    assert_eq!(result, restored.output(&Replay)?);
    assert_eq!(result.edges.len(), 3);
    assert!(
        result.edges.iter().all(|edge| edge.consumer == slot &&
            edge.input.kind() == Kind::Selector)
    );
    assert_eq!(
        result.counts,
        BTreeMap::from([
            (pin("early")?, 0),
            (pin("late")?, 0),
            (pin("stable")?, 0)
        ])
    );
    Ok(())
}
