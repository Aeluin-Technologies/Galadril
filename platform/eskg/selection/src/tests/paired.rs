use std::cell::Cell;

use eskg_associative::Status;
use eskg_core::{Cancellation, Error, Extent, Kind, Record, Ref};
use knowledge_contract_fixtures::{context, run, site};
use knowledge_contracts::{Purpose, Role, Site};

use crate::{Input, PROFILE, select};

type Entry = (Role, i64, Input);

struct Live;
impl Cancellation for Live {
    fn cancelled(&self) -> bool {
        false
    }
}

fn addr(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "deployment", kind, key, "r1")
}

fn row(kind: Kind, key: &str) -> Result<Record, Error> {
    Ok(Record {
        reference: addr(kind, key)?,
        extent: Extent::Point(1),
    })
}

fn edge(target: &str, ordinal: u32) -> Result<Input, Error> {
    Ok(Input::Mention {
        from: addr(Kind::Concept, "hub")?,
        to: addr(Kind::Passage, target)?,
        evidence: addr(Kind::Evidence, "source")?,
        ordinal,
    })
}

fn approved() -> Result<Vec<Entry>, Error> {
    Ok(vec![
        (
            Role::Control,
            1,
            Input::Membership(addr(Kind::Selector, "set")?),
        ),
        (Role::Record, 1, Input::Vertex(row(Kind::Concept, "hub")?)),
        (
            Role::Evidence,
            1,
            Input::Vertex(row(Kind::Evidence, "source")?),
        ),
        (Role::Candidate, 1, Input::Vertex(row(Kind::Passage, "a")?)),
        (Role::Candidate, 1, Input::Vertex(row(Kind::Passage, "b")?)),
        (
            Role::Control,
            1,
            Input::Control(row(Kind::Passage, "control-only")?),
        ),
        (Role::Seed, 10, Input::Prior(addr(Kind::Concept, "hub")?)),
        (Role::Link, 3, edge("a", 0)?),
    ])
}

fn materialize(entries: Vec<Entry>) -> Result<Vec<Site<Input>>, Error> {
    entries
        .into_iter()
        .zip(0..)
        .map(|((role, value, payload), position)| {
            site(position, role, value, payload)
                .map_err(|_| Error::InvalidTuple)
        })
        .collect()
}

#[derive(Debug, PartialEq)]
struct Transcript {
    ranked: Vec<(String, u64)>,
    status: Status,
    step: u32,
    dependencies: Vec<Input>,
}

fn evaluate(
    expected: &[Site<Input>],
    proposed: &[Site<Input>],
) -> Result<Transcript, Error> {
    let ctx = context(Purpose::Ranking, "tenant", "scope", PROFILE, "rank", 1)
        .map_err(|_| Error::InvalidTuple)?;
    run(&ctx, expected, proposed, |admitted| {
        let result = select(admitted, &Live)?;
        Ok(Transcript {
            ranked: result
                .passages()
                .map(|(id, mass)| {
                    (id.key().to_owned(), mass.value().to_bits())
                })
                .collect(),
            status: result.status(),
            step: result.step(),
            dependencies: result
                .sites()
                .iter()
                .map(|site| site.payload.clone())
                .collect(),
        })
    })
    .map_err(|_| Error::Denied)?
}

#[test]
fn denied_readable_candidates_do_not_fill_zero_slots() -> Result<(), Error> {
    let base = materialize(approved()?)?;
    let absent = evaluate(&base, &base)?;
    let mut raw: Vec<_> =
        approved()?.into_iter().map(|entry| (true, entry)).collect();
    let readable = Input::Vertex(row(Kind::Passage, "aa")?);
    raw.push((false, (Role::Candidate, 1, readable.clone())));
    raw.push((false, (Role::Link, 100, edge("b", 1)?)));
    raw.push((
        false,
        (Role::Seed, 999, Input::Prior(addr(Kind::Passage, "b")?)),
    ));
    raw.push((false, (Role::Link, -1, edge("missing", 2)?)));
    assert!(raw.iter().any(|(_, (_, _, item))| item == &readable));
    let selected = materialize(
        raw.into_iter()
            .filter_map(|(admit, item)| admit.then_some(item))
            .collect(),
    )?;
    let paired = evaluate(&base, &selected)?;
    assert_eq!(paired, absent);
    assert_eq!(paired.ranked.len(), 2);
    assert_eq!(paired.ranked.last(), Some(&("b".to_owned(), 0)));
    assert_eq!(paired.dependencies.len(), base.len());
    Ok(())
}

#[test]
fn changed_sites_fail_before_staging() -> Result<(), Error> {
    let expected = materialize(approved()?)?;
    let ctx = context(Purpose::Ranking, "tenant", "scope", PROFILE, "rank", 1)
        .map_err(|_| Error::InvalidTuple)?;
    for replacement in [
        (Role::Link, 3, edge("b", 0)?),
        (Role::Link, 4, edge("a", 0)?),
        (Role::Seed, 3, Input::Prior(addr(Kind::Passage, "a")?)),
    ] {
        let mut proposed = approved()?;
        proposed.pop();
        proposed.push(replacement);
        let altered = materialize(proposed)?;
        let reached = Cell::new(false);
        assert!(
            run(&ctx, &expected, &altered, |_| reached.set(true)).is_err()
        );
        assert!(!reached.get());
    }
    Ok(())
}

#[test]
fn explicit_bridge_changes_the_winner_only_when_endorsed() -> Result<(), Error>
{
    let mut entries = approved()?;
    entries.push((Role::Link, 9, edge("b", 1)?));
    let joint = materialize(entries)?;
    let result = evaluate(&joint, &joint)?;
    assert_eq!(
        result.ranked.first().map(|(key, _)| key.as_str()),
        Some("b")
    );
    Ok(())
}
