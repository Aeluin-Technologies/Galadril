use std::cell::Cell;

use super::*;

#[test]
fn interval_overlap_matches_enumerated_shared_instants() -> Result<(), Error> {
    let mut extents = vec![Extent::Unknown];
    for a in -4..=4 {
        extents.extend([Extent::Point(a), Extent::From(a)]);
        for b in -4..=4 {
            assert_eq!(Extent::period(a, b).is_ok(), a < b);
            if a < b {
                extents.push(Extent::period(a, b)?);
            }
        }
    }
    for &a in &extents {
        for &b in &extents {
            let expected = (-5..=5).any(|t| a.contains(t) && b.contains(t));
            assert_eq!(a.overlaps(b), expected, "{a:?}, {b:?}");
        }
    }
    Ok(())
}

#[test]
fn all_cuts_match_replayed_point_updates() -> Result<(), Error> {
    for mut tape in 0..256_u32 {
        let mut history = History::new("tenant")?;
        let mut replay = vec![(0, None)];
        let mut previous = None;
        for revision in 1..=4 {
            let current =
                reference(Kind::Observation, "key", &revision.to_string())?;
            let time = i64::from(tape % 4);
            tape /= 4;
            let cut = history.apply(vec![Edit::write(
                previous,
                current.clone(),
                Extent::Point(time),
            )])?;
            replay.push((cut, Some(time)));
            previous = Some(current);
        }
        let retired = reference(Kind::Observation, "key", "retired")?;
        let end = history.apply(vec![Edit::retire(
            previous.ok_or(Error::Unavailable)?,
            retired.clone(),
        )])?;
        replay.push((end, None));
        for (cut, expected) in replay {
            for t in -1..=4 {
                assert_eq!(
                    history
                        .select_at(retired.stable(), cut, TimeFilter::At(t))?
                        .is_some(),
                    expected == Some(t)
                );
            }
        }
        assert!(
            history
                .apply(vec![Edit::write(
                    Some(retired),
                    reference(Kind::Observation, "key", "reused")?,
                    Extent::Point(1)
                )])
                .is_err()
        );
    }
    Ok(())
}

fn generated(mask: u8) -> Result<Vec<Record>, Error> {
    (0..4)
        .rev()
        .filter(|i| mask & (1 << i) != 0)
        .map(|i| {
            Ok(Record {
                reference: reference(Kind::Entity, &i.to_string(), "1")?,
                extent: Extent::Point(i),
            })
        })
        .collect()
}

#[test]
fn replay_all_subset_deltas() -> Result<(), Error> {
    for a in 0..16 {
        for b in 0..16 {
            let old = snapshot(1, generated(a)?)?;
            let new = snapshot(2, generated(b)?)?;
            let batch = old.changes_to(&new, Key::new("retry")?)?;
            let mut state = old
                .records()
                .iter()
                .collect::<std::collections::BTreeSet<_>>();
            for change in batch.changes() {
                if let Some(row) = &change.before {
                    assert!(state.remove(row));
                }
                if let Some(row) = &change.after {
                    assert!(state.insert(row));
                }
            }
            assert!(state.into_iter().eq(new.records()));
            assert_eq!(
                batch.changes().len(),
                usize::try_from((a ^ b).count_ones())
                    .map_err(|_| Error::Budget)?
            );
            assert_eq!(batch.before_selectors(), old.selectors());
            assert_eq!(batch.after_selectors(), new.selectors());
        }
    }
    Ok(())
}

struct Revoke(Cell<bool>);
impl AdmitCut for Revoke {
    fn check(&self, _: &Admission) -> Result<(), Error> {
        if self.0.get() {
            Err(Error::Denied)
        } else {
            Ok(())
        }
    }

    fn includes(&self, _: &Admission, _: &Ref) -> Result<bool, Error> {
        self.0.set(true);
        Ok(true)
    }
}
struct Cancel;
impl Cancellation for Cancel {
    fn cancelled(&self) -> bool {
        true
    }
}
#[test]
fn admission_cancels_before_read_and_rechecks_at_handoff() -> Result<(), Error>
{
    let mut history = History::new("tenant")?;
    history.apply(vec![Edit::write(
        None,
        reference(Kind::Passage, "7", "1")?,
        Extent::Point(1),
    )])?;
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
    let gate = Revoke(Cell::new(false));
    assert_eq!(
        admit(&history, request.clone(), &gate, &Cancel),
        Err(Error::Cancelled)
    );
    assert!(!gate.0.get());
    assert_eq!(
        admit(&history, request, &gate, &Restricted),
        Err(Error::Denied)
    );
    Ok(())
}

#[test]
fn scoped_keys_are_injective_and_bounded() -> Result<(), Error> {
    let line = reference(Kind::Entity, "7", "1")?;
    for other in [
        Ref::new("other", "installation", Kind::Entity, "7", "1")?,
        Ref::new("tenant", "other", Kind::Entity, "7", "1")?,
        reference(Kind::Observation, "7", "1")?,
        reference(Kind::Entity, "07", "1")?,
    ] {
        assert_ne!(line.stable(), other.stable());
    }
    for key in ["", "\u{0}", "x\ny", " x", "x ", "\t", "\u{2003}", "\u{7f}"] {
        assert_eq!(Key::new(key), Err(Error::InvalidKey));
    }
    assert_ne!(Key::new("é")?, Key::new("e\u{301}")?);
    assert!(Key::new(&"é".repeat(128)).is_ok());
    assert_eq!(Key::new(&"é".repeat(129)), Err(Error::InvalidKey));
    Ok(())
}

#[test]
fn scoped_history_rejects_reuse_and_foreign_updates() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    let first = reference(Kind::Event, "occurrence", "a")?;
    let next = reference(Kind::Event, "occurrence", "b")?;
    let foreign =
        Ref::new("another", "installation", Kind::Event, "occurrence", "a")?;
    history.apply(vec![Edit::write(None, first.clone(), Extent::Point(1))])?;
    history.apply(vec![Edit::write(
        Some(first.clone()),
        next.clone(),
        Extent::Point(2),
    )])?;
    assert_eq!(
        history.apply(vec![Edit::write(
            Some(next.clone()),
            first,
            Extent::Point(3)
        )]),
        Err(Error::Conflict)
    );
    assert_eq!(history.head(foreign.stable(), 2), Err(Error::Scope));
    assert_eq!(
        history.apply(vec![
            Edit::retire(
                next.clone(),
                reference(Kind::Event, "occurrence", "c")?
            ),
            Edit::write(None, foreign, Extent::Unknown)
        ]),
        Err(Error::Scope)
    );
    assert_eq!(history.cut(), 2);
    assert_eq!(
        history
            .head(next.stable(), 2)?
            .map(|r| r.edit().reference()),
        Some(&next)
    );
    Ok(())
}

#[test]
fn split_accepts_only_exact_partitions() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    let original = reference(Kind::State, "state", "1")?;
    history.apply(vec![Edit::write(
        None,
        original.clone(),
        Extent::period(0, 5)?,
    )])?;
    for first in -1..=1 {
        for left in 1..=4 {
            for right in 1..=4 {
                for end in 4..=6 {
                    if first >= left || right >= end {
                        continue;
                    }
                    let edits = vec![
                        Edit::retire(
                            original.clone(),
                            reference(Kind::State, "state", "2")?,
                        ),
                        Edit::derive(
                            reference(Kind::State, "left", "1")?,
                            Extent::period(first, left)?,
                            vec![original.clone()],
                        )?,
                        Edit::derive(
                            reference(Kind::State, "right", "1")?,
                            Extent::period(right, end)?,
                            vec![original.clone()],
                        )?,
                    ];
                    let cover = (-1..=6).all(|t| {
                        let count = [first..left, right..end]
                            .iter()
                            .filter(|range| range.contains(&t))
                            .count();
                        count == usize::from((0..5).contains(&t))
                    });
                    assert_eq!(history.plan_edit(edits).is_ok(), cover);
                }
            }
        }
    }
    Ok(())
}

#[test]
fn replay_identity_binds_both_private_recording_cuts() -> Result<(), Error> {
    let batch = |before, after| {
        let old = Snapshot::new(
            "tenant",
            Key::new("read")?,
            Key::new("profile")?,
            before,
            1,
            generated(1)?,
            vec![],
        )?;
        let next = Snapshot::new(
            "tenant",
            Key::new("read")?,
            Key::new("profile")?,
            after,
            2,
            generated(2)?,
            vec![],
        )?;
        old.changes_to(&next, Key::new("retry")?)
    };
    let original = batch(1001, 1003)?;
    let diagnostics = format!("{original:?}");
    assert!(!diagnostics.contains("1001"));
    assert!(!diagnostics.contains("1003"));
    assert_eq!(original, batch(1001, 1003)?);
    for retry in [batch(1002, 1003)?, batch(1001, 1004)?] {
        assert_eq!(original.changes(), retry.changes());
        assert_ne!(original, retry);
    }
    Ok(())
}

struct DenyThenCancel(Cell<u32>);
impl Cancellation for DenyThenCancel {
    fn cancelled(&self) -> bool {
        self.0.get() > 0
    }
}
impl AdmitCut for DenyThenCancel {
    fn check(&self, _: &Admission) -> Result<(), Error> {
        Ok(())
    }

    fn includes(&self, _: &Admission, _: &Ref) -> Result<bool, Error> {
        self.0.set(self.0.get() + 1);
        Ok(false)
    }
}
#[test]
fn denied_history_still_stops_at_cancellation() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    history.apply(
        generated(15)?
            .into_iter()
            .map(|record| Edit::write(None, record.reference, record.extent))
            .collect(),
    )?;
    let request = Admission {
        tenant: Key::new("tenant")?,
        scope: Key::new("restricted")?,
        profile: Key::new("profile")?,
        cut: 1,
        frontier: 1,
        filter: None,
        selectors: vec![],
        limit: 0,
    };
    let gate = DenyThenCancel(Cell::new(0));
    assert_eq!(
        admit(&history, request, &gate, &gate),
        Err(Error::Cancelled)
    );
    assert_eq!(gate.0.get(), 1);
    Ok(())
}
