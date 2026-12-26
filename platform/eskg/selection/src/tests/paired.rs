use std::cell::Cell;

use eskg_associative::Status;
use eskg_core::{Cancellation, Error, Extent, Kind, Record, Ref};
use knowledge_contract_fixtures::{context, owner, run, site_for};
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
            site_for("tenant", position, role, value, payload)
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
    let result = select(owner(&ctx, expected, false), &ctx, proposed, &Live)
        .map_err(|_| Error::Denied)?;
    let mut dependencies = vec![];
    for influence in result.influences() {
        let index =
            usize::try_from(influence.site).map_err(|_| Error::Conflict)?;
        let site = expected.get(index).ok_or(Error::Conflict)?;
        assert_eq!(&influence.input, site.payload.dependency());
        assert_eq!(site.position, influence.occurrence);
        dependencies.push(site.payload.clone());
    }
    Ok(Transcript {
        ranked: result
            .passages()
            .map(|(id, mass)| (id.key().to_owned(), mass.value().to_bits()))
            .collect(),
        status: result.status(),
        step: result.step(),
        dependencies,
    })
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

#[test]
fn revoke_a_discarded_control_or_cancel_during_ranking() -> Result<(), Error> {
    let expected = materialize(approved()?)?;
    let ctx = context(Purpose::Ranking, "tenant", "scope", PROFILE, "rank", 1)
        .map_err(|_| Error::InvalidTuple)?;
    assert!(
        select(owner(&ctx, &expected, true), &ctx, &expected, &Live).is_err()
    );
    struct Stop(Cell<u32>);
    impl Cancellation for Stop {
        fn cancelled(&self) -> bool {
            self.0.set(self.0.get() + 1);
            self.0.get() >= 6
        }
    }
    let stop = Stop(Cell::new(0));
    assert!(
        select(owner(&ctx, &expected, false), &ctx, &expected, &stop).is_err()
    );
    assert!(stop.0.get() >= 6);
    Ok(())
}

#[test]
fn unsupported_shapes_and_auxiliary_endpoints_are_terminal()
-> Result<(), Error> {
    for bad in [
        (Role::Record, 1, Input::Vertex(row(Kind::Passage, "extra")?)),
        (Role::Link, 2, edge("control-only", 1)?),
        (
            Role::Seed,
            2,
            Input::Prior(addr(Kind::Passage, "control-only")?),
        ),
        (Role::Seed, 2, Input::Prior(addr(Kind::Evidence, "source")?)),
        (Role::Signal, 2, Input::Prior(addr(Kind::Passage, "a")?)),
        (Role::Link, i64::from(u32::MAX) + 1, edge("b", 1)?),
        (Role::Link, -1, edge("b", 1)?),
        (Role::Link, 9, edge("b", 0)?),
        (
            Role::Control,
            1,
            Input::Control(Record {
                reference: Ref::new(
                    "other",
                    "deployment",
                    Kind::Passage,
                    "a",
                    "r1",
                )?,
                extent: Extent::Point(1),
            }),
        ),
    ] {
        let mut entries = approved()?;
        entries.push(bad);
        let roster = materialize(entries)?;
        assert_eq!(evaluate(&roster, &roster), Err(Error::Denied));
    }
    Ok(())
}

#[test]
fn a_link_never_confers_seed_authority() -> Result<(), Error> {
    let mut entries = approved()?;
    entries.retain(|(role, _, _)| *role != Role::Seed);
    let links = materialize(entries)?;
    let result = evaluate(&links, &links)?;
    assert_eq!(result.status, Status::NoSeeds);
    assert!(result.ranked.is_empty());
    assert_eq!(result.dependencies.len(), links.len());
    let mut entries = approved()?;
    entries.retain(|(role, _, _)| *role != Role::Link);
    let seeds = materialize(entries)?;
    let result = evaluate(&seeds, &seeds)?;
    assert_eq!(result.ranked, [("a".to_owned(), 0), ("b".to_owned(), 0)]);
    Ok(())
}

#[test]
fn ranking_reserves_the_complete_local_budget() -> Result<(), Error> {
    use knowledge_contract_fixtures::LIMITS;

    use crate::budget::profile;
    let mut limits = LIMITS;
    limits.iterations = 201;
    limits.hops = 201;
    limits.comparisons = 8 * 8 * 32 + 8 * 202;
    assert!(profile(8, limits).is_ok());
    limits.comparisons -= 1;
    assert_eq!(profile(8, limits).err(), Some(Error::Budget));
    limits.comparisons += 1;
    limits.iterations -= 1;
    assert_eq!(profile(8, limits).err(), Some(Error::Budget));
    limits.iterations += 1;
    limits.hops -= 1;
    assert_eq!(profile(8, limits).err(), Some(Error::Budget));
    Ok(())
}

#[test]
fn controls_and_rank_losers_survive_the_seed_cap() -> Result<(), Error> {
    let mut entries = approved()?;
    for n in 0..65 {
        let id = format!("extra-{n}");
        entries.push((
            Role::Candidate,
            1,
            Input::Vertex(row(Kind::Passage, &id)?),
        ));
        entries.push((
            Role::Seed,
            100,
            Input::Prior(addr(Kind::Passage, &id)?),
        ));
    }
    let complete = materialize(entries)?;
    let result = evaluate(&complete, &complete)?;
    assert_eq!(result.ranked.len(), 67);
    assert_eq!(
        result.ranked.iter().filter(|(_, bits)| *bits == 0).count(),
        3
    );
    assert_eq!(result.dependencies.len(), complete.len());
    let mut missing = complete.clone();
    missing.pop();
    assert_eq!(evaluate(&complete, &missing), Err(Error::Denied));
    Ok(())
}

#[test]
fn profile_and_membership_are_required_even_for_empty_results()
-> Result<(), Error> {
    let sites = materialize(vec![(
        Role::Control,
        1,
        Input::Membership(addr(Kind::Selector, "empty")?),
    )])?;
    for (purpose, profile) in
        [(Purpose::Cohort, PROFILE), (Purpose::Ranking, "unapproved")]
    {
        let ctx = context(purpose, "tenant", "scope", profile, "rank", 1)
            .map_err(|_| Error::InvalidTuple)?;
        assert!(
            select(owner(&ctx, &sites, false), &ctx, &sites, &Live).is_err()
        );
    }
    assert_eq!(evaluate(&sites, &sites)?.status, Status::NoSeeds);
    let controls = materialize(vec![(
        Role::Control,
        1,
        Input::Control(row(Kind::Passage, "control-only")?),
    )])?;
    assert_eq!(evaluate(&controls, &controls), Err(Error::Denied));
    Ok(())
}

#[test]
fn distinct_port_slots_cannot_evade_one_graph_row_limit() -> Result<(), Error>
{
    use knowledge_contract_fixtures::LIMITS;
    let mut entries = approved()?;
    entries.push((Role::Link, 2, edge("b", 1)?));
    let sites = materialize(entries)?;
    let mut limits = LIMITS;
    limits.fan_out = 2;
    assert!(crate::budget::endpoints(&sites, limits).is_ok());
    limits.fan_out = 1;
    assert_eq!(crate::budget::endpoints(&sites, limits), Err(Error::Budget));
    limits.fan_out = 2;
    limits.per_row = 1;
    assert_eq!(crate::budget::endpoints(&sites, limits), Err(Error::Budget));
    Ok(())
}

#[test]
fn two_authorized_directions_reach_a_second_installation() -> Result<(), Error>
{
    let mut entries = approved()?;
    entries.retain(|(role, _, _)| !matches!(role, Role::Seed | Role::Link));
    let remote =
        Ref::new("tenant", "other-deployment", Kind::Passage, "b", "r1")?;
    entries.push((
        Role::Candidate,
        1,
        Input::Vertex(Record {
            reference: remote.clone(),
            extent: Extent::Point(1),
        }),
    ));
    entries.push((Role::Seed, 1, Input::Prior(addr(Kind::Passage, "a")?)));
    entries.push((
        Role::Link,
        1,
        Input::Mention {
            from: addr(Kind::Passage, "a")?,
            to: addr(Kind::Concept, "hub")?,
            evidence: addr(Kind::Evidence, "source")?,
            ordinal: 0,
        },
    ));
    let base = materialize(entries.clone())?;
    entries.push((
        Role::Link,
        1,
        Input::Mention {
            from: addr(Kind::Concept, "hub")?,
            to: remote.clone(),
            evidence: addr(Kind::Evidence, "source")?,
            ordinal: 1,
        },
    ));
    let joint = materialize(entries)?;
    let ctx = context(Purpose::Ranking, "tenant", "scope", PROFILE, "rank", 1)
        .map_err(|_| Error::InvalidTuple)?;
    let baseline = select(owner(&ctx, &base, false), &ctx, &base, &Live)
        .map_err(|_| Error::Denied)?;
    assert!(
        baseline
            .passages()
            .any(|(id, m)| id == &remote && m.value() == 0.)
    );
    assert!(select(owner(&ctx, &base, false), &ctx, &joint, &Live).is_err());
    let approved = select(owner(&ctx, &joint, false), &ctx, &joint, &Live)
        .map_err(|_| Error::Denied)?;
    let expected = 0.85_f64.powi(2) / (1. + 0.85 + 0.85_f64.powi(2));
    assert!(
        approved
            .passages()
            .any(|(id, m)| id == &remote &&
                (m.value() - expected).abs() < 2e-11)
    );
    assert!(
        approved
            .passages()
            .any(|(id, m)| id.issuer() == "deployment" &&
                id.key() == "b" &&
                m.value() == 0.)
    );
    Ok(())
}
