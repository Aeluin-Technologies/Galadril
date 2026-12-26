use std::cell::Cell;

use knowledge_contract_fixtures::{LIMITS, context, owner, site};
use knowledge_contracts::*;

type Entry = Site<(u32, u32)>;
fn setup() -> Result<(Context, [Entry; 2]), Refused> {
    let request =
        context(Purpose::Ranking, "1", "scope", "profile", "operation", 1)?;
    let sites = [
        site(0, Role::Control, 1, (0, 0))?,
        site(1, Role::Link, 42, (1, 2))?,
    ];
    Ok((request, sites))
}
struct Gate<'a> {
    context: &'a Context,
    expected: &'a [Entry],
    spent: &'a Cell<bool>,
    denied: Option<Action>,
    actor: Option<Pin>,
    limit: Limits,
    sink: Classification,
}
impl<'a> Gate<'a> {
    fn new(
        context: &'a Context,
        expected: &'a [Entry],
        spent: &'a Cell<bool>,
    ) -> Self {
        Self {
            context,
            expected,
            spent,
            denied: None,
            actor: None,
            limit: LIMITS,
            sink: Classification::Public,
        }
    }
}
impl Owner<(u32, u32)> for Gate<'_> {
    fn matches_payload(
        &self,
        expected: &(u32, u32),
        proposed: &(u32, u32),
    ) -> bool {
        expected == proposed
    }

    fn reserve(&self) -> Result<Manifest<'_, (u32, u32)>, Refused> {
        if self.spent.replace(true) {
            return Err(Refused);
        }
        Ok(Manifest {
            context: self.context,
            sites: self.expected,
            clearance: Clearance::new(Classification::Restricted),
            ambient: Flow::new(Classification::Public),
            sink: Flow::new(self.sink),
            host: LIMITS,
            profile: LIMITS,
        })
    }

    fn approve(
        &self,
        context: &Context,
        site: &Entry,
        subject: &Principal,
        action: Action,
    ) -> Result<Limits, Refused> {
        if (self.denied == Some(action) &&
            self.actor
                .as_ref()
                .is_none_or(|actor| *actor == subject.actor)) ||
            context != self.context ||
            !self.expected.contains(site)
        {
            return Err(Refused);
        }
        Ok(self.limit)
    }

    fn fence(
        &self,
        context: &Context,
        sites: &[Entry],
    ) -> Result<(), Refused> {
        if self.context != context || self.expected != sites {
            return Err(Refused);
        }
        Ok(())
    }
}
fn refused(
    gate: impl Owner<(u32, u32)>,
    context: &Context,
    proposed: &[Entry],
) {
    let entered = Cell::new(false);
    assert_eq!(
        calculate(gate, context, proposed, |_| {
            entered.set(true);
            Ok(())
        }),
        Err(Refused)
    );
    assert!(!entered.get());
}

#[test]
fn exact_integer_route_requires_every_decision() -> Result<(), Refused> {
    let (request, roster) = setup()?;
    assert_eq!(
        calculate(
            owner(&request, &roster, false),
            &request,
            &roster,
            |inputs| Ok(inputs.sites().last().ok_or(Refused)?.value)
        )?,
        42
    );
    for action in [
        Action::Read,
        Action::Export,
        Action::Import,
        Action::Transform,
        Action::Influence,
        Action::Endorse,
        Action::Handoff,
    ] {
        let spent = Cell::new(false);
        let gate = Gate {
            denied: Some(action),
            ..Gate::new(&request, &roster, &spent)
        };
        refused(gate, &request, &roster);
    }
    Ok(())
}

#[test]
fn complete_manifest_blocks_site_and_attribution_substitution()
-> Result<(), Refused> {
    let (request, [control, mut link]) = setup()?;
    let mut coauthor = link.producer.principal.clone();
    coauthor.actor = Pin::new("Coauthor")?;
    link.writers.push(coauthor);
    link.writers.sort();
    let expected = [control.clone(), link.clone()];
    let reject = |proposed: &[Entry]| {
        refused(owner(&request, &expected, false), &request, proposed)
    };
    reject(std::slice::from_ref(&control));
    reject(std::slice::from_ref(&link));
    reject(&[control.clone(), link.clone(), link.clone()]);
    for mutation in 0..14 {
        let mut altered = link.clone();
        match mutation {
            0 => altered.writers.truncate(1),
            1 => altered.payload.1 = 3,
            2 => altered.value = 43,
            3 => altered.position = 0,
            4 => altered.role = Role::Seed,
            5 => altered.roots.clear(),
            6 => altered.target = control.target.clone(),
            7 => altered.producer.principal.ledger = Pin::new("other")?,
            8 => altered.producer.principal.installation = Pin::new("other")?,
            9 => altered.producer.port = altered.consumer.port.clone(),
            10 => altered.route = Pin::new("reversed")?,
            11 => altered.producer.deployment = Pin::new("stale")?,
            12 => altered.owners.clear(),
            _ => altered.consumer.unit = altered.consumer.time.clone(),
        }
        reject(&[control.clone(), altered]);
    }
    let mut changed = request.clone();
    changed.operation = Pin::new("replayed")?;
    refused(owner(&request, &expected, false), &changed, &expected);
    Ok(())
}

#[test]
fn structural_failures_survive_an_exact_owner_roster() -> Result<(), Refused> {
    let (request, [control, link]) = setup()?;
    for mutation in 0..10 {
        let mut altered = link.clone();
        match mutation {
            0 => altered.writers.extend(link.writers.clone()),
            1 => altered.roots.extend(link.roots.clone()),
            2 => altered.owners.clear(),
            3 => altered.consumer.unit = altered.consumer.time.clone(),
            4 => altered.producer.bounds = Bounds::new(0, 5).ok_or(Refused)?,
            5 => altered.consumer.bounds = Bounds::new(0, 5).ok_or(Refused)?,
            6 => altered.position = 0,
            7 => altered.producer.principal.tenant = Pin::new("other")?,
            8 => altered.role = Role::Cohort(CohortRole::Outcome),
            _ => std::mem::swap(&mut altered.producer, &mut altered.consumer),
        }
        let roster = [control.clone(), altered];
        refused(owner(&request, &roster, false), &request, &roster);
    }
    let mut lone = link;
    lone.position = 0;
    let roster = [lone];
    refused(owner(&request, &roster, false), &request, &roster);
    Ok(())
}

#[test]
fn failed_write_burns_operation_and_revocation_discards_staged_output()
-> Result<(), Refused> {
    let (request, mut roster) = setup()?;
    for row in &mut roster {
        row.consumer.flow = Flow::new(Classification::Confidential);
    }
    let spent = Cell::new(false);
    refused(Gate::new(&request, &roster, &spent), &request, &roster);
    assert!(spent.get());
    let permissive = Gate {
        sink: Classification::Restricted,
        ..Gate::new(&request, &roster, &spent)
    };
    refused(permissive, &request, &roster);
    let fresh = Cell::new(false);
    let allowed = Gate {
        sink: Classification::Restricted,
        ..Gate::new(&request, &roster, &fresh)
    };
    calculate(allowed, &request, &roster, |_| Ok(()))?;
    let (request, roster) = setup()?;
    let entered = Cell::new(false);
    assert_eq!(
        calculate(owner(&request, &roster, true), &request, &roster, |_| {
            entered.set(true);
            Ok(42)
        }),
        Err(Refused)
    );
    assert!(entered.get());
    Ok(())
}

#[test]
fn checked_cumulative_ceilings_include_controls() -> Result<(), Refused> {
    let (request, roster) = setup()?;
    let exact = Limits {
        sites: 2,
        roots: 2,
        bytes: 2048,
        per_writer: 2,
        per_route: 2,
        per_target: 1,
        per_row: 1,
        edge_mass: 42,
        fan_out: 1,
        ..LIMITS
    };
    for mutation in 0..=10 {
        let mut limit = exact;
        match mutation {
            0 => limit.sites -= 1,
            1 => limit.roots -= 1,
            2 => limit.bytes -= 1,
            3 => limit.per_writer -= 1,
            4 => limit.per_route -= 1,
            5 => limit.per_target -= 1,
            6 => limit.per_row -= 1,
            7 => limit.edge_mass -= 1,
            8 => limit.fan_out -= 1,
            9 => limit.transfers = 0,
            _ => {},
        }
        let spent = Cell::new(false);
        let gate = Gate {
            limit,
            ..Gate::new(&request, &roster, &spent)
        };
        if mutation == 10 {
            calculate(gate, &request, &roster, |admitted| {
                assert_eq!(admitted.limits(), exact);
                Ok(())
            })?;
        } else {
            refused(gate, &request, &roster);
        }
    }
    let mut sites = roster.to_vec();
    for position in 2..=3 {
        sites.push(site(position, Role::Link, i64::MAX, (1, 2))?);
    }
    refused(owner(&request, &sites, false), &request, &sites);
    Ok(())
}

#[derive(Clone, Debug)]
struct Destination {
    id: u32,
    endpoint: u32,
}
impl PartialEq for Destination {
    fn eq(&self, other: &Self) -> bool {
        self.id == other.id
    }
}
impl Eq for Destination {}

struct Canonical<'a> {
    context: &'a Context,
    sites: &'a [Site<Destination>],
}
impl Owner<Destination> for Canonical<'_> {
    fn matches_payload(
        &self,
        expected: &Destination,
        proposed: &Destination,
    ) -> bool {
        expected.id == proposed.id && expected.endpoint == proposed.endpoint
    }

    fn reserve(&self) -> Result<Manifest<'_, Destination>, Refused> {
        Ok(Manifest {
            context: self.context,
            sites: self.sites,
            clearance: Clearance::new(Classification::Restricted),
            ambient: Flow::new(Classification::Public),
            sink: Flow::new(Classification::Public),
            host: LIMITS,
            profile: LIMITS,
        })
    }

    fn approve(
        &self,
        _: &Context,
        _: &Site<Destination>,
        _: &Principal,
        _: Action,
    ) -> Result<Limits, Refused> {
        Ok(LIMITS)
    }

    fn fence(
        &self,
        _: &Context,
        _: &[Site<Destination>],
    ) -> Result<(), Refused> {
        Ok(())
    }
}

#[test]
fn identity_equality_cannot_substitute_a_directed_endpoint()
-> Result<(), Refused> {
    let (request, _) = setup()?;
    let expected = [
        site(0, Role::Control, 1, Destination { id: 1, endpoint: 0 })?,
        site(1, Role::Link, 42, Destination { id: 2, endpoint: 7 })?,
    ];
    let mut proposal = expected.clone();
    proposal.last_mut().ok_or(Refused)?.payload.endpoint = 9;
    assert_eq!(proposal, expected);
    let gate = Canonical {
        context: &request,
        sites: &expected,
    };
    let entered = Cell::new(false);
    assert_eq!(
        calculate(gate, &request, &proposal, |input| {
            entered.set(true);
            Ok(input.sites().last().ok_or(Refused)?.payload.endpoint)
        }),
        Err(Refused)
    );
    assert!(!entered.get());
    Ok(())
}

#[test]
fn each_original_writer_and_affected_owner_needs_independent_approval()
-> Result<(), Refused> {
    let (request, [control, mut link]) = setup()?;
    let mut coauthor = link.producer.principal.clone();
    coauthor.actor = Pin::new("WriterTwo")?;
    let mut second_target = request.consumer.clone();
    second_target.actor = Pin::new("TargetTwo")?;
    link.writers.push(coauthor.clone());
    link.owners.push(second_target.clone());
    let expected = [control, link];
    let proposed = expected.clone();
    for (action, principal) in [
        (Action::Influence, &coauthor),
        (Action::Endorse, &second_target),
        (Action::Read, &request.consumer),
        (Action::Read, &request.requester),
    ] {
        let spent = Cell::new(false);
        let gate = Gate {
            denied: Some(action),
            actor: Some(principal.actor.clone()),
            ..Gate::new(&request, &expected, &spent)
        };
        refused(gate, &request, &proposed);
    }
    let spent = Cell::new(false);
    calculate(
        Gate::new(&request, &expected, &spent),
        &request,
        &proposed,
        |admitted| {
            assert!(std::ptr::eq(admitted.sites(), expected.as_slice()));
            Ok(())
        },
    )?;
    Ok(())
}

#[test]
fn controls_cannot_restrict_one_branch_and_escape_through_another()
-> Result<(), Refused> {
    let (request, [mut control, link]) = setup()?;
    control.control.purposes = Some(
        ["Cohort".parse().map_err(|_| Refused)?]
            .into_iter()
            .collect(),
    );
    let roster = [control, link];
    refused(owner(&request, &roster, false), &request, &roster);
    let (request, [mut control, link]) = setup()?;
    control.control.destinations = Some(
        ["External".parse().map_err(|_| Refused)?]
            .into_iter()
            .collect(),
    );
    let roster = [control, link];
    refused(owner(&request, &roster, false), &request, &roster);
    Ok(())
}

#[test]
fn cohort_uses_cannot_be_substituted_for_a_feature() -> Result<(), Refused> {
    let request =
        context(Purpose::Cohort, "1", "scope", "cohort", "study", 1)?;
    let expected = [
        site(0, Role::Control, 1, (0, 0))?,
        site(1, Role::Cohort(CohortRole::Feature), 42, (1, 2))?,
    ];
    assert_eq!(
        calculate(
            owner(&request, &expected, false),
            &request,
            &expected,
            |input| Ok(input.sites().last().ok_or(Refused)?.value)
        )?,
        42
    );
    for replacement in [
        Role::Seed,
        Role::Candidate,
        Role::Cohort(CohortRole::Outcome),
        Role::Cohort(CohortRole::Exclusion),
    ] {
        let mut proposed = expected.clone();
        proposed.last_mut().ok_or(Refused)?.role = replacement;
        refused(owner(&request, &expected, false), &request, &proposed);
    }
    Ok(())
}

#[test]
fn raw_optional_omissions_preserve_exact_debits_and_required_omissions_refuse()
-> Result<(), Refused> {
    let (request, [control, link]) = setup()?;
    let expected = [control, link, site(2, Role::Seed, 7, (1, 0))?];
    let limits = Limits {
        sites: 3,
        bytes: 3072,
        roots: 3,
        edge_mass: 42,
        seed_mass: 7,
        ..LIMITS
    };
    for omitted in 0..8_u32 {
        for denied_mask in 0..16_u32 {
            let mut raw = Vec::new();
            for slot in 0..=3 {
                if denied_mask & (1 << slot) != 0 {
                    let mut denied =
                        site(u32::MAX, Role::Link, i64::MAX, (99, 99))?;
                    denied.bytes = u64::MAX;
                    raw.push((false, denied));
                }
                if let Some(row) = expected.get(slot) &&
                    omitted & (1 << slot) == 0
                {
                    raw.push((true, row.clone()));
                }
            }
            let proposed: Vec<_> = raw
                .into_iter()
                .filter_map(|(eligible, site)| eligible.then_some(site))
                .collect();
            let spent = Cell::new(false);
            let gate = Gate {
                limit: limits,
                ..Gate::new(&request, &expected, &spent)
            };
            let actual = calculate(gate, &request, &proposed, |admitted| {
                Ok(admitted
                    .sites()
                    .iter()
                    .map(|s| s.value)
                    .collect::<Vec<_>>())
            });
            let oracle = if omitted == 0 {
                Ok(vec![1, 42, 7])
            } else {
                Err(Refused)
            };
            assert_eq!(
                actual, oracle,
                "omission={omitted}, denied={denied_mask}"
            );
        }
    }
    Ok(())
}
