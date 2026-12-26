//! Materialize every typed incoming occurrence using only the signed edits.
use std::cell::Cell;

use super::*;

#[derive(Default)]
struct Ledger {
    deny_previous: bool,
    revoke_after_planning: bool,
    started: Cell<bool>,
    calls: Cell<usize>,
    removed: Cell<usize>,
    added: Cell<usize>,
}

impl eskg_core::Cancellation for Ledger {
    fn cancelled(&self) -> bool {
        false
    }
}
impl Owner for Ledger {
    type Output = BTreeSet<Influence>;

    fn readmit(&self, old: Option<&Cut>, _next: &Cut) -> Result<(), Error> {
        if old.is_some() &&
            (self.deny_previous ||
                (self.revoke_after_planning &&
                    self.started.replace(true)))
        {
            Err(Error::Denied)
        } else {
            Ok(())
        }
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        self.calls.set(self.calls.get() + 1);
        let mut output = work.previous.cloned().unwrap_or_default();
        let mut removed = 0;
        let mut added = 0;
        for consumer in work.dirty {
            let mut inserting = false;
            for edit in work.input_changes(consumer) {
                match edit {
                    InputChange::Removed(edge) => {
                        assert!(!inserting);
                        assert_eq!(&edge.consumer, consumer);
                        assert!(output.remove(edge));
                        removed += 1;
                    },
                    InputChange::Added(edge) => {
                        inserting = true;
                        assert_eq!(&edge.consumer, consumer);
                        assert!(output.insert(edge.clone()));
                        added += 1;
                    },
                }
            }
        }
        self.removed.set(removed);
        self.added.set(added);
        Ok(output)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        let mut expected = next.index.incoming.values().flatten();
        if expected.clone().count() != value.len() ||
            !expected.all(|edge| value.contains(edge))
        {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

fn support(frontier: u64, mask: u8) -> Result<Cut, Error> {
    let root = reference(Kind::Observation, "fact")?;
    let sink = reference(Kind::Assertion, "statement")?;
    let report = reference(Kind::Projection, "report")?;
    let edge = premise(&root, &sink);
    let links = [
        edge.clone(),
        Influence {
            site: 1,
            ..edge.clone()
        },
        Influence {
            occurrence: 1,
            ..edge.clone()
        },
        Influence {
            group: 1,
            ..edge.clone()
        },
        Influence {
            kind: InfluenceKind::Provenance,
            ..edge
        },
    ];
    let mut edges: Vec<_> = links
        .into_iter()
        .enumerate()
        .filter(|(bit, _)| mask & (1 << bit) != 0)
        .map(|(_, edge)| edge)
        .collect();
    edges.push(Influence {
        kind: InfluenceKind::Execution,
        ..premise(&sink, &report)
    });
    admitted(
        frontier,
        vec![at(&root), at(&sink), at(&report)],
        edges,
        vec![],
    )
}

#[test]
fn every_edit_to_site_group_kind_or_occurrence_replays_exactly_once()
-> Result<(), Error> {
    let expected_sink = reference(Kind::Assertion, "statement")?;
    let expected_report = reference(Kind::Projection, "report")?;
    for previous in 0..32_u8 {
        for next in 0..32_u8 {
            let owner = Ledger::default();
            let mut view = Projection::build(support(1, previous)?, &owner)?;
            let plan =
                view.apply(Key::new("repair")?, support(2, next)?, &owner)?;
            assert_eq!(
                plan.dirty().contains(&expected_sink),
                previous != next
            );
            assert_eq!(
                plan.dirty().contains(&expected_report),
                previous != next
            );
            assert_eq!(
                owner.removed.get(),
                usize::try_from((previous & !next).count_ones())
                    .map_err(|_| Error::Budget)?
            );
            assert_eq!(
                owner.added.get(),
                usize::try_from((next & !previous).count_ones())
                    .map_err(|_| Error::Budget)?
            );
            let fresh = Ledger::default();
            let replay = Projection::build(support(2, next)?, &fresh)?;
            assert_eq!(view.output(&owner)?, replay.output(&fresh)?);
        }
    }
    Ok(())
}

#[test]
fn denied_previous_manifest_never_reaches_a_fresh_owner() -> Result<(), Error>
{
    let owner = Ledger::default();
    let mut view = Projection::build(support(1, 31)?, &owner)?;
    let guarded = Ledger {
        deny_previous: true,
        ..Ledger::default()
    };
    assert_eq!(
        view.apply(Key::new("revoke")?, support(2, 8)?, &guarded)
            .err(),
        Some(Error::Denied)
    );
    assert_eq!(guarded.calls.get(), 0);
    drop(view);
    let fresh = Projection::build(support(2, 8)?, &guarded)?;
    let absent = Projection::build(support(2, 8)?, &owner)?;
    assert_eq!(guarded.removed.get(), 0);
    assert_eq!(fresh.output(&guarded)?, absent.output(&owner)?);
    Ok(())
}

#[test]
fn revoked_while_planning_cannot_observe_a_retired_alternative()
-> Result<(), Error> {
    let mut view = Projection::build(support(1, 31)?, &Ledger::default())?;
    let owner = Ledger {
        revoke_after_planning: true,
        ..Ledger::default()
    };
    assert_eq!(
        view.apply(Key::new("revoke")?, support(2, 8)?, &owner)
            .err(),
        Some(Error::Denied)
    );
    assert_eq!(owner.calls.get(), 0);
    Ok(())
}

#[test]
fn cold_solver_rebuild_uses_only_current_influences() -> Result<(), Error> {
    let owner = Ledger::default();
    let mut view = Projection::build(support(1, 31)?, &owner)?;
    let a = reference(Kind::Observation, "fact")?;
    let b = reference(Kind::Hypothesis, "bridge")?;
    let edge = Influence {
        kind: InfluenceKind::Probabilistic,
        ..premise(&a, &b)
    };
    let cut = admitted(2, vec![at(&a), at(&b)], vec![edge.clone()], vec![])?;
    let plan = view.apply(Key::new("coupled")?, cut, &owner)?;
    assert!(plan.rebuild_required());
    assert_eq!(owner.removed.get(), 0);
    assert_eq!(owner.added.get(), 1);
    assert_eq!(view.output(&owner)?, &BTreeSet::from([edge]));
    Ok(())
}

fn fanout(frontier: u64, group: u32) -> Result<Cut, Error> {
    let source = reference(Kind::Observation, "fact")?;
    let mut rows = vec![at(&source)];
    let mut edges = Vec::new();
    for target in 0..256 {
        let sink = reference(Kind::Assertion, &target.to_string())?;
        rows.push(at(&sink));
        for site in 0..32 {
            edges.push(Influence {
                site,
                group,
                ..premise(&source, &sink)
            });
        }
    }
    admitted(frontier, rows, edges, vec![])
}

#[test]
fn replacing_a_wide_fanout_emits_at_most_the_two_manifests()
-> Result<(), Error> {
    let owner = Ledger::default();
    let mut view = Projection::build(fanout(1, 0)?, &owner)?;
    assert_eq!(owner.added.get(), 8192);
    let plan = view.apply(Key::new("replace")?, fanout(2, 1)?, &owner)?;
    assert_eq!(plan.dirty().len(), 256);
    assert_eq!((owner.removed.get(), owner.added.get()), (8192, 8192));
    view.apply(Key::new("unchanged")?, fanout(3, 1)?, &owner)?;
    assert_eq!((owner.removed.get(), owner.added.get()), (0, 0));
    Ok(())
}

struct GroupOwner;
impl eskg_core::Cancellation for GroupOwner {
    fn cancelled(&self) -> bool {
        false
    }
}
impl Owner for GroupOwner {
    type Output = SupportGroups;

    fn readmit(&self, _old: Option<&Cut>, _next: &Cut) -> Result<(), Error> {
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        work.repair_groups(self)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        let mut oracle: BTreeMap<_, Vec<_>> = BTreeMap::new();
        for edge in next
            .index
            .incoming
            .values()
            .flatten()
            .filter(|edge| edge.kind == InfluenceKind::Logical)
        {
            oracle
                .entry((&edge.consumer, edge.group))
                .or_default()
                .push(edge);
        }
        for members in oracle.values_mut() {
            members.sort_by_key(|e| (e.site, e.occurrence, &e.input));
        }
        let actual: BTreeMap<_, Vec<_>> = value
            .consumers()
            .flat_map(|id| {
                value
                    .groups(id)
                    .map(move |(g, items)| ((id, g), items.collect()))
            })
            .collect();
        if actual != oracle {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

#[test]
fn materialized_groups_match_exhaustive_partition_at_every_prefix()
-> Result<(), Error> {
    for start in 0..32_u8 {
        let mut view = Projection::build(support(1, start)?, &GroupOwner)?;
        for step in 0..32_u8 {
            let mask = (start + step) % 32;
            let frontier = u64::from(step) + 2;
            view.apply(
                Key::new(&frontier.to_string())?,
                support(frontier, mask)?,
                &GroupOwner,
            )?;
            let fresh =
                Projection::build(support(frontier, mask)?, &GroupOwner)?;
            assert_eq!(view.output(&GroupOwner)?, fresh.output(&GroupOwner)?);
        }
    }
    Ok(())
}

#[test]
fn logical_order_is_site_then_occurrence_even_when_input_order_is_reversed()
-> Result<(), Error> {
    let a = reference(Kind::Observation, "a")?;
    let z = reference(Kind::Observation, "z")?;
    let sink = reference(Kind::Assertion, "statement")?;
    let first = premise(&z, &sink);
    let last = Influence {
        site: 1,
        ..premise(&a, &sink)
    };
    let cut = admitted(
        1,
        vec![at(&a), at(&z), at(&sink)],
        vec![last.clone(), first.clone()],
        vec![],
    )?;
    let view = Projection::build(cut, &GroupOwner)?;
    let (_, items) = view
        .output(&GroupOwner)?
        .groups(&sink)
        .next()
        .ok_or(Error::Unavailable)?;
    assert_eq!(items.collect::<Vec<_>>(), [&first, &last]);
    Ok(())
}
