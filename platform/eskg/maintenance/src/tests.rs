use std::collections::BTreeSet;

use eskg_core::{Error, Extent, Influence, InfluenceKind, Kind, Record, Ref};

use super::*;

fn reference(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "installation", kind, key, "v1")
}

fn premise(input: &Ref, consumer: &Ref) -> Influence {
    Influence {
        input: input.clone(),
        consumer: consumer.clone(),
        kind: InfluenceKind::Logical,
        site: 0,
        group: 0,
        occurrence: 0,
    }
}

#[test]
fn first_arrival_invalidates_an_empty_window() -> Result<(), Error> {
    let selector = reference(Kind::Selector, "window")?;
    let window = Subscription::new(
        selector.clone(),
        "installation",
        Kind::Observation,
        Extent::period(7, 9)?,
    )?;
    let record = Record {
        reference: reference(Kind::Observation, "7")?,
        extent: Extent::Point(7),
    };
    let before = admitted(1, vec![], vec![], vec![window.clone()])?;
    let after = admitted(2, vec![record], vec![], vec![window])?;
    let mut view = Projection::build(before, &Never)?;
    assert!(
        view.apply(Key::new("first")?, after, &Never)?
            .dirty()
            .contains(&selector)
    );
    assert_eq!(view.output(&Never)?.get(&selector), Some(&1));
    Ok(())
}

#[test]
fn loss_of_last_external_root_reaches_both_members_of_a_cycle()
-> Result<(), Error> {
    let root = reference(Kind::Observation, "root")?;
    let c = reference(Kind::Assertion, "c")?;
    let d = reference(Kind::Assertion, "d")?;
    let old = Dependencies::new(
        [premise(&root, &c), premise(&c, &d), premise(&d, &c)],
        [],
    )?;
    let new = Dependencies::new([premise(&c, &d), premise(&d, &c)], [])?;
    let reached = old.closure(&new, BTreeSet::from([root.clone()]), &Never)?;
    assert_eq!(reached, BTreeSet::from([root, c, d]));
    Ok(())
}

struct Never;
impl eskg_core::Cancellation for Never {
    fn cancelled(&self) -> bool {
        false
    }
}

use std::collections::BTreeMap;

use eskg_core::{Key, Snapshot};

fn window(key: &str, start: i64, end: i64) -> Result<Subscription, Error> {
    Subscription::new(
        reference(Kind::Selector, key)?,
        "installation",
        Kind::Observation,
        Extent::period(start, end)?,
    )
}

fn fixture(frontier: u64, image: Option<Extent>) -> Result<Cut, Error> {
    let windows = [
        window("first", 1, 5)?,
        window("second", 7, 9)?,
        window("untouched", 10, 12)?,
    ];
    let mut records = Vec::new();
    if let Some(extent) = image {
        records.push(Record {
            reference: Ref::new(
                "tenant",
                "installation",
                Kind::Observation,
                "7",
                &frontier.to_string(),
            )?,
            extent,
        });
    }
    let snapshot = Snapshot::new(
        "tenant",
        Key::new("scope")?,
        Key::new("profile")?,
        frontier,
        frontier,
        records,
        windows.iter().map(|w| w.selector.clone()).collect(),
    )?;
    Ok(Cut::new(snapshot, Dependencies::new([], windows)?))
}

impl Owner for Never {
    type Output = BTreeMap<Ref, u64>;

    fn readmit(&self, _old: Option<&Cut>, _next: &Cut) -> Result<(), Error> {
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        let mut output = work.previous.cloned().unwrap_or_default();
        for key in work.dirty {
            if let Some(n) = work.counts.get(key) {
                output.insert(key.clone(), *n);
            } else {
                output.remove(key);
            }
        }
        Ok(output)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        if value.len() != next.snapshot().selectors().len() {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

#[test]
fn moved_head_retracts_old_membership_and_changes_empty_window()
-> Result<(), Error> {
    let mut view =
        Projection::build(fixture(1, Some(Extent::period(1, 5)?))?, &Never)?;
    let plan = view.apply(
        Key::new("move")?,
        fixture(2, Some(Extent::period(7, 9)?))?,
        &Never,
    )?;
    assert!(plan.dirty().contains(&reference(Kind::Selector, "first")?));
    assert!(plan.dirty().contains(&reference(Kind::Selector, "second")?));
    assert!(
        !plan
            .dirty()
            .contains(&reference(Kind::Selector, "untouched")?)
    );
    assert_eq!(
        view.output(&Never)?
            .get(&reference(Kind::Selector, "first")?),
        Some(&0)
    );
    assert_eq!(
        view.output(&Never)?
            .get(&reference(Kind::Selector, "second")?),
        Some(&1)
    );
    Ok(())
}

fn admitted(
    frontier: u64,
    rows: Vec<Record>,
    edges: Vec<Influence>,
    reads: Vec<Subscription>,
) -> Result<Cut, Error> {
    let snapshot = Snapshot::new(
        "tenant",
        Key::new("scope")?,
        Key::new("profile")?,
        frontier,
        frontier,
        rows,
        reads.iter().map(|r| r.selector.clone()).collect(),
    )?;
    Ok(Cut::new(snapshot, Dependencies::new(edges, reads)?))
}

fn at(reference: &Ref) -> Record {
    Record {
        reference: reference.clone(),
        extent: Extent::Point(1),
    }
}

#[test]
fn a_recomputed_producer_also_reaches_its_set_consumers() -> Result<(), Error>
{
    let root = reference(Kind::Observation, "root")?;
    let item = reference(Kind::Assertion, "item")?;
    let selector = reference(Kind::Selector, "read")?;
    let read = Subscription::partition(
        selector.clone(),
        "installation",
        Kind::Assertion,
    )?;
    let old = admitted(
        1,
        vec![at(&root), at(&item)],
        vec![premise(&root, &item)],
        vec![read.clone()],
    )?;
    let new = admitted(2, vec![at(&item)], vec![], vec![read])?;
    let mut view = Projection::build(old, &Never)?;
    let plan = view.apply(Key::new("withdraw")?, new, &Never)?;
    assert!(plan.dirty().contains(&selector));
    Ok(())
}

#[test]
fn a_subscription_cannot_launder_an_execution_cycle() -> Result<(), Error> {
    let item = reference(Kind::Run, "item")?;
    let selector = reference(Kind::Selector, "read")?;
    let mut cycle = premise(&selector, &item);
    cycle.kind = InfluenceKind::Execution;
    let read = Subscription::partition(selector, "installation", Kind::Run)?;
    let cut = admitted(1, vec![at(&item)], vec![cycle], vec![read])?;
    assert!(matches!(
        Projection::build(cut, &Never),
        Err(Error::InvalidLineage)
    ));
    Ok(())
}

mod failures;
mod replay;
