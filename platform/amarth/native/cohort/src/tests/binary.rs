//! Joined cohort, graph and native identification acceptance vectors.

use amarth_graph::{CandidateGraph, Edge, Family, Limits};

use super::*;

struct Trial {
    analysis: BinaryStudy,
    sites: Vec<Site<CohortSite>>,
}

fn trial(cut: u64, bow: bool, rows: u64) -> Test<Trial> {
    let s = study()?;
    let pin = |key| Revision::new(s.scope(), key, cut);
    let ctx = context(
        Purpose::Cohort,
        "1",
        "2",
        BINARY_PROFILE,
        &format!("estimate-{cut}"),
        cut,
    )?;
    let mut frame = fixture()?.1.frame();
    frame.sampling = pin(5)?;
    let mut columns = Vec::new();
    let mut axes = Vec::new();
    for (role, key) in ROLES.into_iter().zip((1..=13).rev()) {
        let mut column = declaration(role, key)?;
        if matches!(
            role,
            Use::Outcome | Use::Feature | Use::Adjustment | Use::Treatment
        ) {
            column.variable = Variable::new(
                column.variable.id(),
                Domain::Binary,
                GraphRole::Observed,
            )?;
            axes.push(column.variable);
        }
        columns.push(column);
    }
    let members = (0..=rows)
        .map(|key| pin(100 + key))
        .collect::<Result<Vec<_>, _>>()?;
    let plan = StudyPlan::new(&ctx, frame, members.clone(), columns.clone())?;
    let x = axes.first().ok_or("missing treatment")?.id();
    let y = axes.last().ok_or("missing outcome")?.id();
    let mut edges = vec![Edge::directed(x, y, pin(22)?)?];
    if bow {
        edges.push(Edge::bidirected(x, y, pin(22)?)?)
    }
    let graph = CandidateGraph::new(
        s,
        pin(20)?,
        if bow { Family::Admg } else { Family::Dag },
        axes,
        edges,
        Limits::default(),
    )?
    .validate()?;
    let design = CompleteDesign {
        law: pin(21)?,
        premises: pin(22)?,
        independent_units: pin(23)?,
        eligible_population: frame.population,
        unselected_sampling: frame.sampling,
        identity_preprocessing: frame.preprocessing,
        review: pin(24)?,
    };
    let analysis = BinaryStudy::new(plan, graph, design, true)?;
    let mut sites = vec![site(
        0,
        Role::Control,
        1,
        CohortSite::Analysis(Box::new(analysis.clone())),
    )?];
    for (index, member) in (0..).zip(members) {
        for column in &columns {
            let outside = index == rows;
            let role = column.role;
            if outside &&
                !matches!(
                    role,
                    Use::Eligibility | Use::Exclusion | Use::Sampling
                )
            {
                continue;
            }
            let i = i64::try_from(index)?;
            let value = match role {
                Use::Eligibility | Use::Sampling => i64::from(!outside),
                Use::Exclusion => i64::from(outside),
                Use::Treatment => i & 1,
                Use::Comparator => 1 - (i & 1),
                Use::Adjustment => (i >> 1) & 1,
                Use::Feature => (i >> 2) & 1,
                Use::Outcome => (i >> 3) & 1,
                Use::Censoring | Use::Missingness => 0,
                _ => 1,
            };
            let position = u32::try_from(sites.len())?;
            sites.push(site(
                position,
                Role::Cohort(role),
                value,
                CohortSite::Input(Recorded {
                    column: *column,
                    member,
                    observation: pin(500 + u64::from(position))?,
                    observed: 2,
                    available: 3,
                }),
            )?);
        }
    }
    Ok(Trial { analysis, sites })
}

impl Trial {
    fn evaluate(&self) -> Result<Assessment<'_>, Refused> {
        estimate(
            owner(self.analysis.plan().context(), &self.sites, false),
            &self.analysis,
            &self.sites,
        )
    }
}

#[test]
fn same_study_correction_requires_fresh_identification() -> Test<()> {
    let original = trial(1, false, 16)?;
    let corrected = trial(2, true, 16)?;
    assert_eq!(
        original.analysis.plan().frame().study,
        corrected.analysis.plan().frame().study
    );
    assert_eq!(
        original.evaluate()?.result(),
        Disposition::Distribution([0.5, 0.5])
    );
    assert_eq!(corrected.evaluate()?.result(), Disposition::Obstructed);
    assert!(
        estimate(
            owner(
                corrected.analysis.plan().context(),
                &corrected.sites,
                false
            ),
            &original.analysis,
            &original.sites
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn missing_joint_support_keeps_the_identification_distinct() -> Test<()> {
    let incomplete = trial(2, false, 15)?;
    assert_eq!(
        incomplete.evaluate()?.result(),
        Disposition::IdentifiedWithoutSupport
    );
    Ok(())
}

#[test]
fn frequency_axes_follow_graph_order_and_corrections_replace_the_sample()
-> Test<()> {
    let original = trial(1, false, 18)?;
    let result = original.evaluate()?;
    let Disposition::Distribution([_, risk]) = result.result() else {
        return Err("missing distribution".into());
    };
    assert!((risk - 4.0 / 9.0).abs() < 1e-12);
    let corrected = trial(2, false, 15)?;
    let query = corrected.analysis.query();
    assert!(amarth_inference::verify(&query, result.proof()).is_err());
    let corrected_result = corrected.evaluate()?;
    assert_eq!(
        corrected_result.result(),
        Disposition::IdentifiedWithoutSupport
    );
    assert_eq!(corrected_result.study().design().law, query.law);
    assert!(matches!(
        amarth_inference::verify(&query, corrected_result.proof())?,
        amarth_inference::Verified::Functional(_)
    ));
    Ok(())
}

#[test]
fn no_reuse_of_cohort_authority_or_silent_complete_case_deletion() -> Test<()>
{
    let mut trial = trial(1, false, 16)?;
    let plan = trial.analysis.plan();
    let ctx = plan.context();
    assert!(
        assemble(owner(ctx, &trial.sites, false), plan, &trial.sites).is_err()
    );
    let mut control = trial.sites.clone();
    control.first_mut().ok_or("missing frame")?.payload =
        CohortSite::Frame(plan.clone());
    assert!(
        estimate(owner(ctx, &control, false), &trial.analysis, &control)
            .is_err()
    );
    assert!(assemble(owner(ctx, &control, false), plan, &control).is_err());
    let (_, ordinary, _) = fixture()?;
    assert!(
        BinaryStudy::new(
            ordinary,
            trial.analysis.query().graph.clone(),
            trial.analysis.design(),
            true
        )
        .is_err()
    );

    trial
        .sites
        .iter_mut()
        .find(|s| s.role == Role::Cohort(Use::Missingness))
        .ok_or("no mask")?
        .value = 1;
    let outcome = trial
        .sites
        .iter()
        .position(|s| s.role == Role::Cohort(Use::Outcome))
        .ok_or("no response")?;
    trial.sites.remove(outcome);
    for (index, site) in trial.sites.iter_mut().enumerate() {
        site.position = u32::try_from(index)?
    }
    assert!(
        assemble(owner(ctx, &trial.sites, false), plan, &trial.sites).is_err()
    );
    assert!(trial.evaluate().is_err());
    Ok(())
}

#[test]
fn a_discarded_exclusion_remains_part_of_the_estimation_fence() -> Test<()> {
    let trial = trial(1, false, 16)?;
    let ctx = trial.analysis.plan().context();
    let full = &trial.sites;
    let attempt = |comparisons| {
        estimate(
            LimitedRoute {
                inner: owner(ctx, full, false),
                comparisons: Some(comparisons),
            },
            &trial.analysis,
            full,
        )
    };
    assert!(
        estimate(
            LimitedRoute {
                inner: owner(ctx, full, false),
                comparisons: None
            },
            &trial.analysis,
            full
        )
        .is_err()
    );
    let exact = 128 + 17 * 32 + (16 * 13 + 3) * 384 + 65536 + 17 * 32;
    assert!(attempt(exact - 1).is_err());
    assert_eq!(
        attempt(exact)?.result(),
        Disposition::Distribution([0.5, 0.5])
    );
    assert!(estimate(owner(ctx, full, true), &trial.analysis, full).is_err());
    let omitted = full.get(..full.len() - 3).ok_or("missing controls")?;
    assert!(
        estimate(owner(ctx, omitted, false), &trial.analysis, omitted)
            .is_err()
    );
    let mut altered = full.clone();
    altered
        .iter_mut()
        .rev()
        .find(|s| s.role == Role::Cohort(Use::Exclusion))
        .ok_or("missing exclusion")?
        .value = 0;
    assert!(
        estimate(owner(ctx, full, false), &trial.analysis, &altered).is_err()
    );
    assert!(
        estimate(owner(ctx, &altered, false), &trial.analysis, &altered)
            .is_err()
    );
    Ok(())
}

#[test]
fn reject_wrong_axis_or_unreviewed_sampling_before_estimation() -> Test<()> {
    let trial = trial(1, false, 16)?;
    let plan = trial.analysis.plan();
    let design = trial.analysis.design();
    let graph = trial.analysis.query().graph;
    let stale = CompleteDesign {
        unselected_sampling: design.review,
        ..design
    };
    assert!(
        BinaryStudy::new(plan.clone(), graph.clone(), stale, true).is_err()
    );
    let mut columns = plan.columns().to_vec();
    let feature = columns
        .iter_mut()
        .find(|c| c.role == Use::Feature)
        .ok_or("missing feature")?;
    feature.variable = Variable::new(
        VariableId::new(plan.frame().study, 42)?,
        Domain::Binary,
        GraphRole::Observed,
    )?;
    let altered = StudyPlan::new(
        plan.context(),
        plan.frame(),
        plan.members().to_vec(),
        columns,
    )?;
    assert!(BinaryStudy::new(altered, graph.clone(), design, true).is_err());
    Ok(())
}
