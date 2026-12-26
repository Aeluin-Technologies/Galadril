use super::*;
use std::cell::Cell;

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
