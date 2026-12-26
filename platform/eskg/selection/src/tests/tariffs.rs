//! Distinct approved GOL slots may converge on one graph endpoint.
use std::cell::Cell;

use eskg_core::{Cancellation, Error, Extent, Kind, Record, Ref};
use knowledge_contract_fixtures::{LIMITS, context, owner, site};
use knowledge_contracts::{
    Action, Context, Limits, Manifest, Owner, Principal, Purpose, Refused,
    Role, Site,
};

use crate::budget::endpoints;
use crate::{Input, PROFILE, select};

fn mention(from: &Ref, to: &Ref, position: u32) -> Result<Site<Input>, Error> {
    let payload = Input::Mention {
        from: from.clone(),
        to: to.clone(),
        evidence: Ref::new("1", "lab", Kind::Evidence, "source", "1")?,
        ordinal: position,
    };
    site(position, Role::Link, 0, payload).map_err(|_| Error::InvalidTuple)
}

#[test]
fn prior_and_zero_weight_mention_share_one_target() -> Result<(), Error> {
    let source = Ref::new("1", "lab", Kind::Concept, "s", "1")?;
    let target = Ref::new("1", "lab", Kind::Passage, "a", "1")?;
    let seed = site(0, Role::Seed, 1, Input::Prior(target.clone()))
        .map_err(|_| Error::InvalidTuple)?;
    let link = mention(&source, &target, 1)?;
    assert_ne!(seed.target, link.target);
    let mut limits = LIMITS;
    limits.per_target = 1;
    let mut sites = [seed, link];
    for _ in 0..2 {
        assert_eq!(endpoints(&sites, limits), Err(Error::Budget));
        sites.reverse();
    }
    limits.per_target = 2;
    endpoints(&sites, limits)
}

#[test]
fn identical_local_keys_keep_distinct_endpoint_budgets() -> Result<(), Error> {
    let source = Ref::new("1", "lab", Kind::Concept, "s", "1")?;
    let target = Ref::new("1", "lab", Kind::Passage, "a", "1")?;
    let remote = Ref::new("1", "other", Kind::Passage, "a", "1")?;
    let seed = site(0, Role::Seed, 1, Input::Prior(target))
        .map_err(|_| Error::InvalidTuple)?;
    let mut limits = LIMITS;
    limits.per_target = 1;
    endpoints(&[seed, mention(&source, &remote, 1)?], limits)
}

struct Capped<'a, O> {
    inner: O,
    limits: Limits,
    handed_off: &'a Cell<bool>,
}

impl<O: Owner<Input>> Owner<Input> for Capped<'_, O> {
    fn reserve(&self) -> Result<Manifest<'_, Input>, Refused> {
        let mut manifest = self.inner.reserve()?;
        manifest.profile = self.limits;
        Ok(manifest)
    }

    fn matches_payload(&self, expected: &Input, proposed: &Input) -> bool {
        self.inner.matches_payload(expected, proposed)
    }

    fn approve(
        &self,
        context: &Context,
        site: &Site<Input>,
        subject: &Principal,
        action: Action,
    ) -> Result<Limits, Refused> {
        self.inner.approve(context, site, subject, action)
    }

    fn fence(
        &self,
        context: &Context,
        sites: &[Site<Input>],
    ) -> Result<(), Refused> {
        self.inner.fence(context, sites)?;
        self.handed_off.set(true);
        Ok(())
    }
}

struct Live;
impl Cancellation for Live {
    fn cancelled(&self) -> bool {
        false
    }
}

fn record(reference: Ref) -> Input {
    Input::Vertex(Record {
        reference,
        extent: Extent::Point(1),
    })
}

#[test]
fn charge_eligibility_seed_and_arrival_before_handoff() -> Result<(), Error> {
    let source = Ref::new("1", "lab", Kind::Concept, "s", "1")?;
    let target = Ref::new("1", "lab", Kind::Passage, "a", "1")?;
    let evidence = Ref::new("1", "lab", Kind::Evidence, "source", "1")?;
    let selector = Ref::new("1", "lab", Kind::Selector, "set", "1")?;
    let entries = [
        (Role::Control, Input::Membership(selector)),
        (Role::Record, record(source.clone())),
        (Role::Candidate, record(target.clone())),
        (Role::Evidence, record(evidence)),
        (Role::Seed, Input::Prior(target.clone())),
    ];
    let mut sites = (0..)
        .zip(entries)
        .map(|(n, (role, payload))| {
            site(n, role, 1, payload).map_err(|_| Error::InvalidTuple)
        })
        .collect::<Result<Vec<_>, _>>()?;
    sites.push(mention(&source, &target, 5)?);
    let ctx = context(Purpose::Ranking, "1", "scope", PROFILE, "rank", 1)
        .map_err(|_| Error::InvalidTuple)?;
    for (target_cap, row_cap, fan_out, allowed) in [
        (3, 2, 1, true),
        (2, 2, 1, false),
        (1, 2, 1, false),
        (3, 1, 1, false),
        (3, 2, 0, false),
    ] {
        let handed_off = Cell::new(false);
        let limits = Limits {
            per_target: target_cap,
            per_row: row_cap,
            fan_out,
            ..LIMITS
        };
        let attempt = Capped {
            inner: owner(&ctx, &sites, false),
            limits,
            handed_off: &handed_off,
        };
        let result = select(attempt, &ctx, &sites, &Live);
        assert_eq!(result.is_ok(), allowed);
        assert_eq!(handed_off.get(), allowed);
    }
    Ok(())
}

#[test]
fn controls_and_unselected_priors_still_debit_the_full_address()
-> Result<(), Error> {
    let mut sites = (0_u32..65)
        .map(|n| {
            let id =
                Ref::new("1", "lab", Kind::Passage, &format!("p{n:02}"), "1")?;
            site(n, Role::Seed, 1, Input::Prior(id))
                .map_err(|_| Error::InvalidTuple)
        })
        .collect::<Result<Vec<_>, _>>()?;
    let control = Input::Control(Record {
        reference: Ref::new("1", "lab", Kind::Passage, "p64", "1")?,
        extent: Extent::Point(1),
    });
    sites.push(
        site(65, Role::Control, 1, control)
            .map_err(|_| Error::InvalidTuple)?,
    );
    for (per_target, per_row, allowed) in
        [(2, 2, true), (1, 2, false), (2, 1, false)]
    {
        let limits = Limits {
            per_target,
            per_row,
            fan_out: 0,
            ..LIMITS
        };
        assert_eq!(endpoints(&sites, limits).is_ok(), allowed);
    }
    Ok(())
}

#[test]
fn parallel_ordinals_consume_distinct_occurrences() -> Result<(), Error> {
    let source = Ref::new("1", "lab", Kind::Concept, "s", "1")?;
    let target = Ref::new("1", "lab", Kind::Passage, "a", "1")?;
    let links = [mention(&source, &target, 0)?, mention(&source, &target, 1)?];
    let exact = Limits {
        per_target: 2,
        per_row: 2,
        fan_out: 2,
        ..LIMITS
    };
    endpoints(&links, exact)?;
    for limits in [
        Limits {
            per_target: 1,
            ..exact
        },
        Limits {
            per_row: 1,
            ..exact
        },
        Limits {
            fan_out: 1,
            ..exact
        },
    ] {
        assert_eq!(endpoints(&links, limits), Err(Error::Budget));
    }
    Ok(())
}
