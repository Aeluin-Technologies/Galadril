use super::*;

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
