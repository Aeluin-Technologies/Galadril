//! Authorization, role coverage and explicit missingness acceptance vectors.

use amarth_graph::{
    Domain, Revision, Role as GraphRole, Scope, Study, Variable, VariableId,
};
use knowledge_contract_fixtures::{context, owner, site};
use knowledge_contracts::{CohortRole as Use, Context, Purpose, Role, Site};

use super::*;

type Test<T> = Result<T, Box<dyn std::error::Error>>;

fn study() -> Test<Study> {
    let scope = Scope::new(1, 2, 3, 4)?;
    Ok(Study::new(
        Revision::new(scope, 1, 1)?,
        Revision::new(scope, 2, 1)?,
    )?)
}

#[test]
fn no_implicit_enrollment_or_omitted_columns() -> Test<()> {
    let s = study()?;
    let frame = Frame {
        study: s,
        population: s.revision(),
        eligibility: s.revision(),
        sampling: s.revision(),
        preprocessing: s.revision(),
        draw: s.revision(),
        start: 1,
        end: 100,
        cutoff: 100,
    };
    let ctx = context(Purpose::Cohort, "1", "2", "study", "enrollment", 1)?;
    assert!(StudyPlan::new(&ctx, frame, vec![s.revision()], vec![]).is_err());
    Ok(())
}

fn declaration(role: Use, key: u64) -> Test<Column> {
    let s = study()?;
    let (domain, kind) = match role {
        Use::Eligibility | Use::Exclusion | Use::Sampling | Use::Censoring => {
            (Domain::Binary, GraphRole::Selection)
        },
        Use::Missingness => (Domain::Binary, GraphRole::Mask),
        Use::Weight | Use::Draw => (Domain::Count, GraphRole::Context),
        Use::Treatment | Use::Comparator => {
            (Domain::Binary, GraphRole::Observed)
        },
        _ => (Domain::Count, GraphRole::Observed),
    };
    Ok(Column {
        role,
        variable: Variable::new(VariableId::new(s, key)?, domain, kind)?,
        measure: Revision::new(s.scope(), 100 + key, 1)?,
    })
}

fn fixture() -> Test<(Context, StudyPlan, Vec<Site<CohortSite>>)> {
    let s = study()?;
    let pin = |key| Revision::new(s.scope(), key, 1);
    let frame = Frame {
        study: s,
        population: pin(3)?,
        eligibility: pin(4)?,
        sampling: pin(5)?,
        preprocessing: pin(6)?,
        draw: pin(7)?,
        start: 1,
        end: 100,
        cutoff: 100,
    };
    let members = vec![pin(10)?, pin(11)?, pin(12)?];
    let columns = ROLES
        .into_iter()
        .zip(1..)
        .map(|(role, key)| declaration(role, key))
        .collect::<Test<Vec<_>>>()?;
    let ctx = context(Purpose::Cohort, "1", "2", "study", "enrollment", 1)?;
    let plan = StudyPlan::new(&ctx, frame, members.clone(), columns.clone())?;
    let mut sites =
        vec![site(0, Role::Control, 1, CohortSite::Frame(plan.clone()))?];
    for member in members {
        for column in &columns {
            let role = column.role;
            if member.key() == 12 &&
                !matches!(
                    role,
                    Use::Eligibility | Use::Exclusion | Use::Sampling
                )
            {
                continue;
            }
            if member.key() == 11 && role == Use::Outcome {
                continue;
            }
            let value = match role {
                Use::Exclusion => i64::from(member.key() == 12),
                Use::Missingness => i64::from(member.key() == 11),
                Use::Censoring | Use::Comparator => 0,
                Use::Outcome => 42,
                _ => 1,
            };
            let position = u32::try_from(sites.len())?;
            let payload = CohortSite::Input(Recorded {
                member,
                column: *column,
                observation: pin(200 + u64::from(position))?,
                observed: 2,
                available: 3,
            });
            sites.push(site(position, Role::Cohort(role), value, payload)?);
        }
    }
    Ok((ctx, plan, sites))
}

#[test]
fn private_assembly_retains_excluded_and_missing_rows() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    let cohort = assemble(owner(&ctx, &sites, false), &plan, &sites)?;
    assert!(matches!(
        cohort.rows(),
        [
            Row::Enrolled {
                outcome: Outcome::Measured(42),
                ..
            },
            Row::Enrolled {
                outcome: Outcome::Missing,
                ..
            },
            Row::Excluded { .. }
        ]
    ));
    assert!(assemble(owner(&ctx, &sites, true), &plan, &sites).is_err());
    Ok(())
}

#[test]
fn every_site_including_exclusion_is_mandatory() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    for index in 0..sites.len() {
        let mut partial = sites.clone();
        partial.remove(index);
        assert!(
            assemble(owner(&ctx, &sites, false), &plan, &partial).is_err()
        );
    }
    let partial = sites.get(..sites.len() - 3).ok_or("short frame")?;
    assert!(assemble(owner(&ctx, partial, false), &plan, partial).is_err());
    Ok(())
}

#[test]
fn no_reuse_between_contrast_roles() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    let mut changed = sites.clone();
    let input = changed
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Feature))
        .ok_or("feature missing")?;
    input.role = Role::Cohort(Use::Outcome);
    assert!(assemble(owner(&ctx, &sites, false), &plan, &changed).is_err());
    assert!(assemble(owner(&ctx, &changed, false), &plan, &changed).is_err());
    Ok(())
}

#[test]
fn no_replay_across_manifest_cuts_or_ranking() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    let mut stale = ctx.clone();
    stale.cut += 1;
    assert!(assemble(owner(&stale, &sites, false), &plan, &sites).is_err());
    let mut ranked = sites;
    let item = ranked
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Feature))
        .ok_or("missing feature")?;
    item.role = Role::Signal;
    assert!(assemble(owner(&ctx, &ranked, false), &plan, &ranked).is_err());
    Ok(())
}

#[test]
fn no_late_or_foreign_measurement_or_silent_complete_case() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    for (role, value) in [
        (Use::Draw, 2),
        (Use::Weight, 0),
        (Use::Treatment, 0),
        (Use::Feature, -1),
        (Use::Missingness, 1),
        (Use::Censoring, 1),
        (Use::Sampling, 0),
        (Use::Exclusion, 2),
    ] {
        let mut changed = sites.clone();
        let item = changed
            .iter_mut()
            .find(|s| s.role == Role::Cohort(role))
            .ok_or("missing role")?;
        item.value = value;
        assert!(
            assemble(owner(&ctx, &changed, false), &plan, &changed).is_err()
        );
    }
    for kind in 0..5 {
        let mut changed = sites.clone();
        let item = changed
            .iter_mut()
            .find(|s| s.role == Role::Cohort(Use::Outcome))
            .ok_or("missing outcome")?;
        let CohortSite::Input(record) = &mut item.payload else {
            return Err("missing scalar".into());
        };
        match kind {
            0 => record.available = 101,
            1 => record.observed = 100,
            2 => {
                record.observation =
                    Revision::new(Scope::new(1, 2, 9, 4)?, 1, 1)?
            },
            3 => record.column.measure = record.observation,
            _ => record.member = record.observation,
        }
        assert!(
            assemble(owner(&ctx, &changed, false), &plan, &changed).is_err()
        );
    }
    Ok(())
}

#[test]
fn one_observation_needs_two_independent_uses() -> Test<()> {
    let (ctx, original, mut sites) = fixture()?;
    let mut columns = original.columns().to_vec();
    let feature = *columns
        .iter()
        .find(|c| c.role == Use::Feature)
        .ok_or("missing feature")?;
    let mapped = Column {
        role: Use::Adjustment,
        ..feature
    };
    *columns
        .iter_mut()
        .find(|c| c.role == Use::Adjustment)
        .ok_or("missing adjustment")? = mapped;
    let plan = StudyPlan::new(
        &ctx,
        original.frame(),
        original.members().to_vec(),
        columns,
    )?;
    let control = sites.first_mut().ok_or("missing control")?;
    control.payload = CohortSite::Frame(plan.clone());
    let mut last = None;
    for site in sites.iter_mut().rev() {
        if let CohortSite::Input(record) = &mut site.payload {
            match record.column.role {
                Use::Feature => last = Some(record.observation),
                Use::Adjustment => {
                    record.observation =
                        last.take().ok_or("missing feature")?;
                    record.column = mapped;
                },
                _ => (),
            }
        }
    }
    let cohort = assemble(owner(&ctx, &sites, false), &plan, &sites)?;
    assert_eq!(cohort.plan(), &plan);
    assert_eq!(cohort.context(), &ctx);
    let mut changed = sites;
    changed
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Feature))
        .ok_or("missing feature")?
        .value = 99;
    assert!(assemble(owner(&ctx, &changed, false), &plan, &changed).is_err());
    Ok(())
}

#[test]
fn incompatible_variable_or_duplicate_membership_blocks_the_plan() -> Test<()>
{
    let (ctx, original, _) = fixture()?;
    let pin = original.frame().population;
    let members = vec![pin, Revision::new(pin.scope(), pin.key(), 2)?];
    assert!(
        StudyPlan::new(
            &ctx,
            original.frame(),
            members,
            original.columns().to_vec()
        )
        .is_err()
    );
    for (role, domain, kind) in [
        (Use::Outcome, Domain::Count, GraphRole::Hidden),
        (Use::Missingness, Domain::Binary, GraphRole::Observed),
        (Use::Adjustment, Domain::Vector(1), GraphRole::Observed),
        (Use::Comparator, Domain::Count, GraphRole::Observed),
    ] {
        let mut columns = original.columns().to_vec();
        let column = columns
            .iter_mut()
            .find(|c| c.role == role)
            .ok_or("missing column")?;
        column.variable = Variable::new(column.variable.id(), domain, kind)?;
        assert!(
            StudyPlan::new(
                &ctx,
                original.frame(),
                original.members().to_vec(),
                columns
            )
            .is_err()
        );
    }
    Ok(())
}

#[test]
fn zero_is_observed_and_censoring_is_preserved() -> Test<()> {
    let (ctx, plan, mut sites) = fixture()?;
    sites
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Outcome))
        .ok_or("missing outcome")?
        .value = 0;
    sites
        .iter_mut()
        .rev()
        .find(|s| s.role == Role::Cohort(Use::Censoring))
        .ok_or("missing censoring")?
        .value = 1;
    let cohort = assemble(owner(&ctx, &sites, false), &plan, &sites)?;
    assert!(matches!(
        cohort.rows(),
        [
            Row::Enrolled {
                outcome: Outcome::Measured(0),
                ..
            },
            Row::Enrolled {
                outcome: Outcome::CensoredAndMissing,
                ..
            },
            Row::Excluded { .. }
        ]
    ));
    Ok(())
}

#[test]
fn one_scalar_cannot_reappear_under_a_conflicting_revision() -> Test<()> {
    let (ctx, plan, mut sites) = fixture()?;
    let key = sites
        .iter()
        .find_map(|s| match &s.payload {
            CohortSite::Input(record)
                if record.column.role == Use::Feature =>
            {
                Some(record.observation)
            },
            _ => None,
        })
        .ok_or("missing feature")?;
    let item = sites
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Outcome))
        .ok_or("missing outcome")?;
    let CohortSite::Input(record) = &mut item.payload else {
        return Err("missing scalar".into());
    };
    record.observation = Revision::new(key.scope(), key.key(), 2)?;
    assert!(assemble(owner(&ctx, &sites, false), &plan, &sites).is_err());
    Ok(())
}

/// Only one exclusion site constrains the cumulative operation.
struct LimitedRoute<O> {
    inner: O,
    comparisons: Option<u64>,
}

impl<O: Owner<CohortSite>> Owner<CohortSite> for LimitedRoute<O> {
    fn reserve(
        &self,
    ) -> Result<knowledge_contracts::Manifest<'_, CohortSite>, Refused> {
        self.inner.reserve()
    }

    fn matches_payload(
        &self,
        expected: &CohortSite,
        proposed: &CohortSite,
    ) -> bool {
        self.inner.matches_payload(expected, proposed)
    }

    fn approve(
        &self,
        context: &Context,
        site: &Site<CohortSite>,
        subject: &knowledge_contracts::Principal,
        action: knowledge_contracts::Action,
    ) -> Result<knowledge_contracts::Limits, Refused> {
        let mut limits = self.inner.approve(context, site, subject, action)?;
        if site.role == Role::Cohort(Use::Exclusion) &&
            site.value == 1 &&
            action == knowledge_contracts::Action::Import
        {
            limits.comparisons = self.comparisons.ok_or(Refused)?;
        }
        Ok(limits)
    }

    fn fence(
        &self,
        context: &Context,
        sites: &[Site<CohortSite>],
    ) -> Result<(), Refused> {
        self.inner.fence(context, sites)
    }
}

#[test]
fn exclusion_route_limits_all_study_comparisons() -> Test<()> {
    let (ctx, plan, sites) = fixture()?;
    let attempt = |comparisons| {
        assemble(
            LimitedRoute {
                inner: owner(&ctx, &sites, false),
                comparisons: Some(comparisons),
            },
            &plan,
            &sites,
        )
    };
    assert_eq!(sites.len(), 29);
    let exact = 128 + 3 * 32 + 28 * 384;
    assert!(attempt(0).is_err());
    assert!(attempt(exact - 1).is_err());
    assert_eq!(attempt(exact)?.rows().len(), 3);
    Ok(())
}

mod binary;
