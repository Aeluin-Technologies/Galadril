use std::cell::Cell;

use super::*;

#[derive(Default)]
struct Guard {
    denied: Cell<bool>,
    cancel: Cell<bool>,
    interrupt_after_solve: Cell<bool>,
    revoke_after_solve: Cell<bool>,
    stale: Cell<bool>,
    calls: Cell<u32>,
}

impl eskg_core::Cancellation for Guard {
    fn cancelled(&self) -> bool {
        self.cancel.get()
    }
}

impl Owner for Guard {
    type Output = u64;

    fn readmit(&self, _old: Option<&Cut>, _next: &Cut) -> Result<(), Error> {
        if self.denied.get() {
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
        self.denied.set(self.revoke_after_solve.get());
        self.cancel.set(self.interrupt_after_solve.get());
        if self.stale.get() {
            return work.previous.copied().ok_or(Error::Unavailable);
        }
        Ok(work.next.snapshot().frontier())
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        if *value != next.snapshot().frontier() {
            Err(Error::Unavailable)
        } else {
            Ok(())
        }
    }
}

#[test]
fn refusal_during_repair_never_installs_the_staged_frontier()
-> Result<(), Error> {
    let owner = Guard::default();
    let mut view = Projection::build(fixture(1, None)?, &owner)?;
    for (flag, error) in [
        (&owner.revoke_after_solve, Error::Denied),
        (&owner.interrupt_after_solve, Error::Cancelled),
        (&owner.stale, Error::Unavailable),
    ] {
        flag.set(true);
        assert_eq!(
            view.apply(Key::new("repair")?, fixture(2, None)?, &owner),
            Err(error)
        );
        if owner.denied.get() || owner.cancel.get() {
            assert_eq!(view.output(&owner), Err(error));
        }
        flag.set(false);
        owner.cancel.set(false);
        owner.denied.set(false);
        assert_eq!(view.output(&owner)?, &1);
    }
    view.apply(Key::new("repair")?, fixture(2, None)?, &owner)?;
    assert_eq!(view.output(&owner)?, &2);
    Ok(())
}

#[test]
fn retries_are_exact_readmitted_and_cannot_reuse_spent_keys()
-> Result<(), Error> {
    let owner = Guard::default();
    let mut view = Projection::build(fixture(1, None)?, &owner)?;
    let key = Key::new("op")?;
    assert_eq!(
        view.apply(key.clone(), fixture(3, None)?, &owner),
        Err(Error::Conflict)
    );
    view.apply(key.clone(), fixture(2, None)?, &owner)?;
    view.apply(key.clone(), fixture(2, None)?, &owner)?;
    assert_eq!(
        view.apply(key.clone(), fixture(2, Some(Extent::Unknown))?, &owner),
        Err(Error::Conflict)
    );
    assert_eq!(
        view.apply(Key::new("late")?, fixture(1, None)?, &owner),
        Err(Error::Conflict)
    );
    owner.denied.set(true);
    assert_eq!(
        view.apply(key.clone(), fixture(2, None)?, &owner),
        Err(Error::Denied)
    );
    assert_eq!(owner.calls.get(), 2);
    owner.denied.set(false);
    view.apply(Key::new("new")?, fixture(3, None)?, &owner)?;
    assert_eq!(
        view.apply(key, fixture(4, None)?, &owner),
        Err(Error::Conflict)
    );
    assert_eq!(owner.calls.get(), 3);
    Ok(())
}

#[test]
fn foreign_tenant_missing_endpoint_and_omitted_subscription_fail_closed()
-> Result<(), Error> {
    let row = reference(Kind::Observation, "row")?;
    let alien =
        Ref::new("other", "installation", Kind::Observation, "row", "v1")?;
    assert_eq!(
        Dependencies::new([premise(&row, &alien)], []),
        Err(Error::Scope)
    );
    let missing = reference(Kind::Assertion, "missing")?;
    let next =
        admitted(2, vec![at(&row)], vec![premise(&row, &missing)], vec![])?;
    let owner = Guard::default();
    let mut view = Projection::build(fixture(1, None)?, &owner)?;
    assert_eq!(
        view.apply(Key::new("foreign")?, next, &owner),
        Err(Error::Scope)
    );
    let mut next = fixture(2, None)?;
    next.index = Dependencies::default();
    assert_eq!(
        view.apply(Key::new("missing")?, next, &owner),
        Err(Error::Unavailable)
    );
    let foreign = Snapshot::new(
        "other",
        Key::new("scope")?,
        Key::new("profile")?,
        2,
        2,
        vec![at(&alien)],
        vec![],
    )?;
    assert_eq!(
        view.apply(
            Key::new("tenant")?,
            Cut::new(foreign, Dependencies::default()),
            &owner
        ),
        Err(Error::Scope)
    );
    assert_eq!(owner.calls.get(), 1);
    Ok(())
}

#[test]
fn budgets_time_bounds_and_checked_arithmetic_fail_closed() -> Result<(), Error>
{
    use crate::domain::invariants::{consolidate, contiguous};
    assert_eq!(consolidate(0, 1, 1), None);
    assert_eq!(consolidate(u64::MAX, 0, 1), None);
    assert_eq!(consolidate(u64::MAX, 1, 1), Some(u64::MAX));
    assert!(!contiguous(u64::MAX, 0));
    assert!(contiguous(u64::MAX - 1, u64::MAX));

    let row = reference(Kind::Observation, "item")?;
    let duplicate = premise(&row, &row);
    assert_eq!(
        Dependencies::new([duplicate.clone(), duplicate], []),
        Err(Error::Conflict)
    );
    let too_large = admitted(1, vec![], vec![], vec![])?;
    let mut view = Projection::build(too_large, &Never)?;
    let mut proposed = fixture(2, None)?;
    let repeated = at(&row);
    let mut rows = Vec::new();
    for n in 0..=INDEX_LIMIT {
        let line = reference(Kind::Observation, &n.to_string())?;
        rows.push(at(&line));
    }
    proposed.snapshot = Snapshot::new(
        "tenant",
        Key::new("scope")?,
        Key::new("profile")?,
        2,
        2,
        rows,
        vec![],
    )?;
    assert_eq!(
        view.apply(Key::new("large")?, proposed, &Never),
        Err(Error::Budget)
    );
    assert_eq!(
        Subscription::new(
            reference(Kind::Selector, "read")?,
            "installation",
            Kind::Observation,
            Extent::Unknown
        ),
        Err(Error::InvalidTime)
    );
    assert_eq!(
        Subscription::partition(
            repeated.reference,
            "installation",
            Kind::Observation
        ),
        Err(Error::InvalidTuple)
    );
    Ok(())
}

#[test]
fn cross_scope_is_rejected_before_visiting_invalid_dependencies()
-> Result<(), Error> {
    let mut view = Projection::build(fixture(1, None)?, &Never)?;
    let cut = Cut::new(
        Snapshot::new(
            "tenant",
            Key::new("foreign")?,
            Key::new("profile")?,
            2,
            2,
            vec![],
            vec![],
        )?,
        Dependencies::new([], [window("unbound", 1, 5)?])?,
    );
    assert_eq!(
        view.apply(Key::new("foreign")?, cut, &Never),
        Err(Error::Scope)
    );
    Ok(())
}

fn dense_misses(
    frontier: u64,
    rows: usize,
    reads: usize,
) -> Result<Cut, Error> {
    let rows = (0..rows)
        .map(|id| {
            Ref::new(
                "tenant",
                "installation",
                Kind::Observation,
                &id.to_string(),
                &frontier.to_string(),
            )
            .map(|r| at(&r))
        })
        .collect::<Result<_, _>>()?;
    let reads = (0..reads)
        .map(|id| window(&id.to_string(), 2, 3))
        .collect::<Result<_, _>>()?;
    admitted(frontier, rows, vec![], reads)
}

#[test]
fn zero_hit_scans_charge_every_comparison_across_both_images()
-> Result<(), Error> {
    let mut view = Projection::build(dense_misses(1, 512, 1024)?, &Never)?;
    assert_eq!(
        view.apply(Key::new("move")?, dense_misses(2, 513, 1024)?, &Never)
            .err(),
        Some(Error::Budget)
    );
    view.apply(Key::new("move")?, dense_misses(2, 512, 1024)?, &Never)?;
    assert!(view.output(&Never)?.values().all(|count| *count == 0));
    Ok(())
}

#[test]
fn cold_and_new_window_scans_share_the_same_exhaustion_policy()
-> Result<(), Error> {
    assert!(matches!(
        Projection::build(dense_misses(1, 1024, 1025)?, &Never),
        Err(Error::Budget)
    ));
    let mut view = Projection::build(dense_misses(1, 1024, 0)?, &Never)?;
    assert_eq!(
        view.apply(Key::new("subscribe")?, dense_misses(2, 0, 1025)?, &Never)
            .err(),
        Some(Error::Budget)
    );
    Ok(())
}

#[test]
fn cancellation_observed_inside_empty_partition_before_exhaustion()
-> Result<(), Error> {
    struct StopAfter(Cell<usize>);
    impl eskg_core::Cancellation for StopAfter {
        fn cancelled(&self) -> bool {
            let left = self.0.get();
            self.0.set(left.saturating_sub(1));
            left == 0
        }
    }
    let cut = dense_misses(1, 1, 1024)?;
    let cancel = StopAfter(Cell::new(500));
    let mut scan = domain::subscriptions::Scan::new(&cancel);
    assert_eq!(cut.counts(&mut scan), Err(Error::Cancelled));
    Ok(())
}

#[test]
fn implicit_producer_checks_and_initial_counts_share_a_budget()
-> Result<(), Error> {
    let cut = dense_misses(1, 513, 1024)?;
    let edges = cut
        .snapshot
        .records()
        .iter()
        .map(|r| premise(&r.reference, &r.reference));
    let index =
        Dependencies::new(edges, cut.index.subscriptions.reads.into_values())?;
    assert!(matches!(
        Projection::build(Cut::new(cut.snapshot, index), &Never),
        Err(Error::Budget)
    ));
    Ok(())
}
