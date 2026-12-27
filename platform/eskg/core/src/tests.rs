use super::*;

mod journal;

fn reference(kind: Kind, key: &str, rev: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "installation", kind, key, rev)
}

#[test]
fn parity_keeps_whole_tuples() -> Result<(), Error> {
    for tuples in [[0, 3, 5, 6], [1, 2, 4, 7]] {
        let mut rows = std::collections::BTreeMap::new();
        for n in tuples {
            let line = reference(Kind::Assertion, &n.to_string(), "v1")?;
            for bit in 0..3 {
                let target = reference(
                    Kind::Entity,
                    &((n >> bit) & 1).to_string(),
                    "v1",
                )?;
                let role = RoleOccurrence::new(
                    &bit.to_string(),
                    0,
                    Address::Exact(target),
                )?;
                rows.entry(line.clone()).or_insert_with(Vec::new).push(role);
            }
        }
        let mut recovered = Vec::new();
        for roles in rows.values() {
            let mut n = 0;
            for (bit, role) in roles.iter().enumerate() {
                n |= i32::from(role.address().stable().key() == "1") << bit;
            }
            recovered.push(n);
        }
        assert_eq!(recovered, tuples);
    }
    Ok(())
}

fn snapshot(cut: u64, records: Vec<Record>) -> Result<Snapshot, Error> {
    Snapshot::new(
        "tenant",
        Key::new("scope")?,
        Key::new("profile")?,
        cut,
        cut,
        records,
        vec![reference(Kind::Selector, "empty", &cut.to_string())?],
    )
}

#[test]
fn diff_checks_bindings_and_completeness() -> Result<(), Error> {
    let first = Record {
        reference: reference(Kind::Observation, "7", "1")?,
        extent: Extent::Point(1),
    };
    let moved = Record {
        reference: reference(Kind::Observation, "7", "2")?,
        extent: Extent::Point(3),
    };
    let old = snapshot(1, vec![first.clone()])?;
    let next = snapshot(2, vec![moved.clone()])?;
    let empty = snapshot(3, vec![])?;
    let operation = Key::new("edit")?;
    assert_eq!(
        old.changes_to(&empty, operation.clone()),
        Err(Error::Conflict)
    );
    assert_eq!(
        old.changes_to(&next, operation.clone())?.changes(),
        &[Change {
            before: Some(first.clone()),
            after: Some(moved.clone())
        }]
    );
    assert_eq!(
        next.changes_to(&empty, operation.clone())?.changes(),
        &[Change {
            before: Some(moved),
            after: None
        }]
    );
    assert!(snapshot(1, vec![first.clone(), first.clone()]).is_err());
    let modified = Record {
        extent: Extent::Unknown,
        ..first
    };
    assert!(
        old.changes_to(&snapshot(2, vec![modified])?, operation)
            .is_err()
    );
    Ok(())
}
#[test]
fn moved_head_never_resurrects_predecessor() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    let first = reference(Kind::Observation, "7", "1")?;
    let second = reference(Kind::Observation, "7", "2")?;
    history.apply(vec![Edit::write(
        None,
        first.clone(),
        Extent::period(0, 10)?,
    )])?;
    history.apply(vec![Edit::write(
        Some(first.clone()),
        second,
        Extent::period(5, 15)?,
    )])?;
    assert!(
        history
            .select_at(first.stable(), 1, TimeFilter::At(3))?
            .is_some()
    );
    assert!(
        history
            .select_at(first.stable(), 2, TimeFilter::At(3))?
            .is_none()
    );
    Ok(())
}
#[test]
fn retry_and_concurrent_successors_are_atomic() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    let a = reference(Kind::Event, "event", "a")?;
    let b = reference(Kind::Event, "event", "b")?;
    let c = reference(Kind::Event, "event", "c")?;
    history.apply(vec![Edit::write(None, a.clone(), Extent::Point(1))])?;
    let stale = Edit::write(Some(a.clone()), c, Extent::Point(3));
    history.plan_edit(vec![stale.clone()])?;
    history.apply(vec![Edit::write(Some(a.clone()), b, Extent::Point(2))])?;
    assert_eq!(history.apply(vec![stale]), Err(Error::Conflict));
    assert_eq!(history.cut(), 2);
    assert_eq!(
        history.select_at(a.stable(), 3, TimeFilter::At(1)),
        Err(Error::Unavailable)
    );
    Ok(())
}

struct Restricted;
impl Cancellation for Restricted {
    fn cancelled(&self) -> bool {
        false
    }
}
impl AdmitCut for Restricted {
    fn check(&self, request: &Admission) -> Result<(), Error> {
        if request.scope.as_str() == "restricted" {
            Ok(())
        } else {
            Err(Error::Denied)
        }
    }

    fn includes(&self, _request: &Admission, r: &Ref) -> Result<bool, Error> {
        Ok(r.issuer() == "installation" && r.revision() != "revoked")
    }
}

#[test]
fn raw_hidden_histories_do_not_change_admitted_inputs() -> Result<(), Error> {
    let mut outputs = Vec::new();
    for hidden in 0..=16 {
        let mut h = History::new("tenant")?;
        let visible = reference(Kind::Observation, "7", "1")?;
        let mut edits =
            vec![Edit::write(None, visible.clone(), Extent::Point(1))];
        for index in 0..hidden {
            let foreign = Ref::new(
                "tenant",
                &format!("hidden-{index}"),
                Kind::Observation,
                "7",
                "1",
            )?;
            edits.push(Edit::write(None, foreign, Extent::Point(1)));
        }
        h.apply(edits)?;
        let request = Admission {
            tenant: Key::new("tenant")?,
            scope: Key::new("restricted")?,
            profile: Key::new("profile")?,
            cut: 1,
            frontier: 1,
            filter: None,
            selectors: vec![],
            limit: 1,
        };
        outputs.push(admit(&h, request.clone(), &Restricted, &Restricted)?);
        h.apply(vec![Edit::write(
            Some(visible),
            reference(Kind::Observation, "7", "revoked")?,
            Extent::Point(1),
        )])?;
        assert!(
            admit(
                &h,
                Admission { cut: 2, ..request },
                &Restricted,
                &Restricted
            )?
            .records()
            .is_empty()
        );
    }
    assert!(outputs.windows(2).all(|pair| matches!(pair,[a,b] if a==b)));
    Ok(())
}

#[test]
fn split_and_merge_preserve_history_and_reject_implicit_gaps()
-> Result<(), Error> {
    let mut h = History::new("tenant")?;
    let state = |key, rev| reference(Kind::State, key, rev);
    let old = state("old", "1")?;
    let left = state("left", "1")?;
    let right = state("right", "1")?;
    h.apply(vec![Edit::write(None, old.clone(), Extent::period(0, 10)?)])?;
    let mut split = vec![
        Edit::retire(old.clone(), state("old", "2")?),
        Edit::derive(left.clone(), Extent::period(0, 2)?, vec![old.clone()])?,
        Edit::derive(
            right.clone(),
            Extent::period(4, 10)?,
            vec![old.clone()],
        )?,
    ];
    assert_eq!(h.apply(split.clone()), Err(Error::InvalidLineage));
    split.push(Edit::gap(
        old.clone(),
        state("gap", "1")?,
        Period::new(2, 4)?,
    ));
    h.apply(split)?;
    let merged = state("merged", "1")?;
    h.apply(vec![
        Edit::retire(left.clone(), state("left", "2")?),
        Edit::retire(right.clone(), state("right", "2")?),
        Edit::derive(
            merged.clone(),
            Extent::period(0, 10)?,
            vec![left.clone(), right.clone()],
        )?,
    ])?;
    for t in -1..=10 {
        for cut in 0..=3 {
            for (line, expected) in [
                (&old, cut == 1 && (0..10).contains(&t)),
                (&left, cut == 2 && (0..2).contains(&t)),
                (&right, cut == 2 && (4..10).contains(&t)),
                (&merged, cut == 3 && (0..10).contains(&t)),
            ] {
                assert_eq!(
                    h.select_at(line.stable(), cut, TimeFilter::At(t))?
                        .is_some(),
                    expected
                );
            }
        }
    }
    Ok(())
}

#[test]
fn clock_boundaries_and_forecast() -> Result<(), Error> {
    let point = Extent::Point(i64::MAX);
    let window = SampleWindow::new(i64::MAX, i64::MAX)?;
    assert!(window.includes(point)?);
    assert!(window.includes(Extent::Unknown).is_err());
    assert!(Extent::From(i64::MAX).overlaps(point));
    assert!(!Extent::period(i64::MIN, i64::MAX)?.overlaps(point));
    assert!(TimeFilter::Undated.matches(Extent::Unknown));
    let mut h = History::new("tenant")?;
    let event = reference(Kind::Event, "event", "1")?;
    h.apply(vec![
        Edit::write(None, event.clone(), point).available_at(5),
    ])?;
    let row = h.head(event.stable(), 1)?.ok_or(Error::Unavailable)?;
    assert!(!row.forecast_eligible(3, 4));
    assert!(!row.forecast_eligible(6, 5));
    assert!(row.forecast_eligible(5, 5));
    Ok(())
}
mod assertions;
mod checkpoint;
mod properties;
