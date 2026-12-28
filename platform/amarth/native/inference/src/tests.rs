//! Counterexamples and independently tabulated intervention laws.
mod orders;

use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{
    CandidateGraph, Domain, Edge, Family, GraphError, Limits, Revision, Role,
    Scope, Study, Variable, VariableId,
};

use super::*;

type Check = Result<(), Box<dyn std::error::Error>>;

pub(super) fn ids() -> Result<[VariableId; 3], GraphError> {
    let scope = Scope::new(1, 2, 3, 4)?;
    let study =
        Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)?;
    Ok([
        VariableId::new(study, 1)?,
        VariableId::new(study, 2)?,
        VariableId::new(study, 3)?,
    ])
}

pub(super) fn graph(
    family: Family,
    vars: &[VariableId],
    edges: Vec<Edge>,
) -> Result<CheckedGraph, GraphError> {
    let study = vars.first().ok_or(GraphError::InvalidValue)?.study();
    let variables = vars
        .iter()
        .map(|&id| Variable::new(id, Domain::Binary, Role::Observed))
        .collect::<Result<_, _>>()?;
    CandidateGraph::new(
        study,
        Revision::new(study.scope(), 3, 1)?,
        family,
        variables,
        edges,
        Limits::default(),
    )?
    .validate()
}

pub(super) fn question(
    g: &CheckedGraph,
    a: VariableId,
    y: VariableId,
) -> Query<'_> {
    Query {
        graph: g,
        law: g.study().projection(),
        premises: g.study().revision(),
        interventions: BTreeMap::from([(a, 1)]),
        outcomes: BTreeSet::from([y]),
    }
}

#[test]
fn bow_obstruction_is_local_to_this_question() -> Check {
    let [a, _, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Admg,
        &[a, y],
        vec![Edge::directed(a, y, pin)?, Edge::bidirected(a, y, pin)?],
    )?;
    let q = question(&g, a, y);
    let proof = identify(&q)?;
    let Verified::Obstruction(obstruction) = verify(&q, &proof)? else {
        return Err("missing obstruction".into());
    };
    assert_eq!(obstruction.query(), &q);
    assert_eq!(obstruction.district(), &BTreeSet::from([y]));
    assert_eq!(obstruction.residual(), &BTreeSet::from([a, y]));
    let reverse = question(&g, y, a);
    assert!(matches!(verify(&reverse, &proof), Err(Error::InvalidProof)));
    assert!(matches!(
        verify(&reverse, &identify(&reverse)?)?,
        Verified::Functional(_)
    ));
    Ok(())
}

#[test]
fn mediator_intercepts_only_without_direct_bypass() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let mut edges = vec![
        Edge::directed(a, m, pin)?,
        Edge::directed(m, y, pin)?,
        Edge::bidirected(a, y, pin)?,
    ];
    let g = graph(Family::Admg, &[a, m, y], edges.clone())?;
    let q = question(&g, a, y);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("front door missed".into());
    };
    // P(m=1 | a)=.2,.8. P(y=1 | a,m)=.1,.5,.5,.9.
    let sample = Sample {
        revision: q.law,
        axes: &[a, m, y],
        counts: &[36, 4, 5, 5, 5, 5, 4, 36],
    };
    let result = f.estimate(sample)?;
    assert!((result.get(1).ok_or("missing risk")? - 0.62).abs() < 1e-12);
    edges.push(Edge::directed(a, y, pin)?);
    let bypass = graph(Family::Admg, &[a, m, y], edges)?;
    let q = question(&bypass, a, y);
    assert!(matches!(
        verify(&q, &identify(&q)?)?,
        Verified::Obstruction(_)
    ));
    Ok(())
}

#[test]
fn dag_parent_sets_and_overlap_are_checked_separately() -> Check {
    let [a, w, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Dag,
        &[a, w, y],
        vec![Edge::directed(w, a, pin)?, Edge::directed(w, y, pin)?],
    )?;
    let q = question(&g, a, y);
    let mut proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("DAG missed".into());
    };
    let mut sample = Sample {
        revision: q.law,
        axes: &[a, w, y],
        counts: &[72, 8, 2, 18, 18, 2, 8, 72],
    };
    let risks = f.estimate(sample)?;
    assert_eq!(risks.len(), 2);
    assert!(risks.iter().all(|p| (p - 0.5).abs() < 1e-14));
    sample.counts = &[72, 8, 0, 0, 0, 0, 8, 72];
    assert_eq!(f.estimate(sample), Err(Error::NoSupport));
    let Expression::Dag(parents) = &mut proof.expression else {
        return Err("missing factors".into());
    };
    parents.clear();
    assert!(matches!(verify(&q, &proof), Err(Error::InvalidProof)));
    Ok(())
}

pub(super) fn responses(
    model: u32,
    noise: u32,
    assigned: Option<(usize, u32)>,
) -> [u32; 3] {
    // One independent binary common cause per permitted bidirected edge,
    // plus one private four-level noise coordinate per structural equation.
    let shared = |edge: u32| -> u32 {
        if model & (8_u32 << edge) == 0 {
            0
        } else {
            (noise >> (6 + edge)) & 1
        }
    };
    let draw = |axis: usize, parents: u32| {
        if let Some((target, value)) = assigned &&
            target == axis
        {
            return value;
        }
        u32::from(((noise >> (2 * axis)) & 3) < 1 + parents % 3)
    };
    let a = draw(0, shared(0) + shared(1));
    let m = draw(1, shared(0) + shared(2) + (model & 1) * a);
    let y = draw(
        2,
        shared(1) +
            shared(2) +
            ((model >> 1) & 1) * a +
            ((model >> 2) & 1) * m,
    );
    [a, m, y]
}

#[test]
fn tiny_structural_models_match_surgical_interventions() -> Check {
    let axes = ids()?;
    let [a, m, y] = axes;
    let pin = a.study().revision();
    let mut verified = 0;
    let mut blocked = 0;
    for model in 0_u32..64 {
        let mut edges = Vec::new();
        for (i, (u, v)) in [(a, m), (a, y), (m, y)].into_iter().enumerate() {
            if model & (1 << i) != 0 {
                edges.push(Edge::directed(u, v, pin)?);
            }
            if model & (8 << i) != 0 {
                edges.push(Edge::bidirected(u, v, pin)?);
            }
        }
        let mut counts = [0_u32; 8];
        for noise in 0..512 {
            let [x, z, r] = responses(model, noise, None);
            *counts
                .get_mut(usize::try_from(4 * x + 2 * z + r)?)
                .ok_or("axis")? += 1;
        }
        let g = graph(Family::Admg, &axes, edges)?;
        for (axis, &treatment) in axes.iter().enumerate() {
            for &outcome in axes.iter().filter(|&&id| id != treatment) {
                let target = axes
                    .iter()
                    .position(|&id| id == outcome)
                    .ok_or("target")?;
                let q = question(&g, treatment, outcome);
                let proof = identify(&q)?;
                match verify(&q, &proof)? {
                    Verified::Obstruction(_) => blocked += 1,
                    Verified::Functional(f) => {
                        let result = f.estimate(Sample {
                            revision: q.law,
                            axes: &axes,
                            counts: &counts,
                        })?;
                        let successes = (0..512)
                            .filter(|&noise| {
                                responses(model, noise, Some((axis, 1)))
                                    .get(target) ==
                                    Some(&1)
                            })
                            .count();
                        let expected =
                            f64::from(u32::try_from(successes)?) / 512.0;
                        assert!(
                            (result.get(1).ok_or("risk")? - expected).abs() <
                                1e-12,
                            "model {model} action {axis} outcome {target}"
                        );
                        verified += 1;
                    },
                }
            }
        }
    }
    assert_eq!(verified + blocked, 384);
    assert_eq!((verified, blocked), (325, 59));
    Ok(())
}

#[test]
fn intervention_extension_can_remove_a_bow_obstruction() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Admg,
        &[a, m, y],
        vec![
            Edge::directed(a, m, pin)?,
            Edge::bidirected(a, m, pin)?,
            Edge::directed(m, y, pin)?,
        ],
    )?;
    let mut q = question(&g, a, y);
    let subset = identify(&q)?;
    assert!(matches!(verify(&q, &subset)?, Verified::Obstruction(_)));
    q.interventions.insert(m, 0);
    assert!(matches!(verify(&q, &subset), Err(Error::InvalidProof)));
    let proof = identify(&q)?;
    assert!(matches!(verify(&q, &proof)?, Verified::Functional(_)));
    Ok(())
}

#[test]
fn mutated_denominator_and_replaced_law_fail_replay() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Admg,
        &[a, m, y],
        vec![Edge::directed(a, m, pin)?, Edge::directed(m, y, pin)?],
    )?;
    let q = question(&g, a, y);
    let mut proof = identify(&q)?;
    let mut altered = q.clone();
    altered.law = pin;
    assert!(matches!(verify(&altered, &proof), Err(Error::InvalidProof)));
    let Expression::Product { blocks, .. } = &mut proof.expression else {
        return Err("product missing".into());
    };
    let step = blocks
        .first_mut()
        .and_then(|b| b.steps.first_mut())
        .ok_or("steps missing")?;
    step.given.insert(step.node);
    assert!(matches!(verify(&q, &proof), Err(Error::InvalidProof)));
    Ok(())
}

#[test]
fn cancel_during_kernel_evaluation_discards_results() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Admg,
        &[a, m, y],
        vec![Edge::directed(a, m, pin)?, Edge::directed(m, y, pin)?],
    )?;
    let q = question(&g, a, y);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("missing functional".into());
    };
    let sample = Sample {
        revision: q.law,
        axes: &[a, m, y],
        counts: &[1; 8],
    };
    let mut checks = 0;
    let cancelled = f.estimate_while(sample, || {
        checks += 1;
        checks < 3
    });
    assert_eq!(cancelled, Err(Error::Interrupted));
    assert_eq!(checks, 3);
    assert_eq!(f.estimate(sample)?, vec![0.5, 0.5]);
    assert_eq!(f.estimate_while(sample, || false), Err(Error::Interrupted));
    Ok(())
}

#[test]
fn reject_reordered_sample_revised_premises_and_foreign_law() -> Check {
    let [a, _, y] = ids()?;
    let g = graph(Family::Dag, &[a, y], Vec::new())?;
    let mut q = question(&g, a, y);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("missing functional".into());
    };
    let mut sample = Sample {
        revision: q.law,
        axes: &[y, a],
        counts: &[1; 4],
    };
    assert_eq!(f.estimate(sample), Err(Error::Invalid));
    let axes = [a, y];
    sample.axes = &axes;
    sample.revision = q.premises;
    assert_eq!(f.estimate(sample), Err(Error::Invalid));
    q.premises = Revision::new(g.study().scope(), 1, 2)?;
    assert!(matches!(verify(&q, &proof), Err(Error::InvalidProof)));
    q.law = Revision::new(Scope::new(9, 2, 3, 4)?, 2, 1)?;
    assert_eq!(identify(&q), Err(Error::Invalid));
    Ok(())
}

#[test]
fn partial_graph_and_hidden_nodes_are_out_of_profile() -> Check {
    let [a, _, y] = ids()?;
    let pin = a.study().revision();
    let pag = graph(
        Family::Pag,
        &[a, y],
        vec![Edge::new(
            a,
            amarth_graph::Mark::Circle,
            y,
            amarth_graph::Mark::Circle,
            pin,
        )?],
    )?;
    assert_eq!(identify(&question(&pag, a, y)), Err(Error::Unsupported));
    let g = CandidateGraph::new(
        a.study(),
        pin,
        Family::Dag,
        vec![
            Variable::new(a, Domain::Binary, Role::Hidden)?,
            Variable::new(y, Domain::Binary, Role::Observed)?,
        ],
        Vec::new(),
        Limits::default(),
    )?
    .validate()?;
    assert_eq!(identify(&question(&g, a, y)), Err(Error::Unsupported));
    Ok(())
}

#[test]
fn exhaustion_is_distinct_from_no_support_and_obstruction() -> Check {
    let [a, _, y] = ids()?;
    let g = CandidateGraph::new(
        a.study(),
        a.study().revision(),
        Family::Dag,
        vec![
            Variable::new(a, Domain::Finite(u32::MAX), Role::Observed)?,
            Variable::new(y, Domain::Binary, Role::Observed)?,
        ],
        Vec::new(),
        Limits::default(),
    )?
    .validate()?;
    let q = question(&g, a, y);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("missing functional".into());
    };
    assert_eq!(
        f.estimate(Sample {
            revision: q.law,
            axes: &[a, y],
            counts: &[]
        }),
        Err(Error::Incomplete)
    );
    let vertices = (1..=17)
        .map(|i| VariableId::new(a.study(), i))
        .collect::<Result<Vec<_>, _>>()?;
    let large = graph(Family::Dag, &vertices, Vec::new())?;
    assert_eq!(identify(&question(&large, a, y)), Err(Error::Incomplete));
    Ok(())
}

#[test]
fn joint_outcomes_retain_canonical_axes_and_ternary_levels() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let g = CandidateGraph::new(
        a.study(),
        pin,
        Family::Dag,
        vec![
            Variable::new(y, Domain::Binary, Role::Observed)?,
            Variable::new(a, Domain::Binary, Role::Observed)?,
            Variable::new(m, Domain::Ordered(3), Role::Observed)?,
        ],
        vec![
            Edge::directed(a, m, pin)?,
            Edge::directed(a, y, pin)?,
            Edge::directed(m, y, pin)?,
        ],
        Limits::default(),
    )?
    .validate()?;
    let mut q = question(&g, a, y);
    q.outcomes.insert(m);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("missing joint distribution".into());
    };
    let actual = f.estimate(Sample {
        revision: q.law,
        axes: &[a, m, y],
        counts: &[1, 1, 1, 1, 1, 1, 1, 2, 3, 4, 5, 6],
    })?;
    assert_eq!(actual.len(), 6);
    for (p, n) in actual.iter().zip(1..=6) {
        assert!((p - f64::from(n) / 21.0).abs() < 1e-14);
    }
    q.interventions.insert(a, 2);
    assert_eq!(identify(&q), Err(Error::Invalid));
    Ok(())
}

#[test]
fn irrelevant_fixed_coordinates_pool_by_observed_parent_stratum() -> Check {
    let [w, x, y] = ids()?;
    let pin = w.study().revision();
    for family in [Family::Admg, Family::Dag] {
        let g = graph(
            family,
            &[w, x, y],
            vec![Edge::directed(w, x, pin)?, Edge::directed(x, y, pin)?],
        )?;
        let mut q = question(&g, x, y);
        q.interventions.insert(x, 0);
        let proof = identify(&q)?;
        let Verified::Functional(f) = verify(&q, &proof)? else {
            return Err("missing chain functional".into());
        };
        for (counts, expected) in [
            ([9, 1, 9, 1, 1, 9, 1, 9], 0.5),
            ([1, 9, 1, 9, 9, 1, 9, 1], 0.5),
            ([27, 3, 9, 1, 1, 9, 27, 3], 0.3),
            ([1, 9, 27, 3, 27, 3, 9, 1], 0.3),
        ] {
            let risks = f.estimate(Sample {
                revision: q.law,
                axes: &[w, x, y],
                counts: &counts,
            })?;
            let risk = *risks.get(1).ok_or("risk missing")?;
            assert!(
                (risk - expected).abs() < 1e-12,
                "{family:?} expected {expected}, got {risk}"
            );
        }
    }
    Ok(())
}

#[test]
fn mixed_district_pools_jointly_without_conditioning_on_responses() -> Check {
    let [w, x, y] = ids()?;
    let z = VariableId::new(w.study(), 4)?;
    let pin = w.study().revision();
    let g = graph(
        Family::Admg,
        &[w, x, y, z],
        vec![
            Edge::directed(w, x, pin)?,
            Edge::directed(x, y, pin)?,
            Edge::bidirected(y, z, pin)?,
        ],
    )?;
    let mut q = question(&g, x, y);
    q.interventions.insert(x, 0);
    q.outcomes.insert(z);
    let proof = identify(&q)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("missing mixed functional".into());
    };
    for counts in [
        [13, 11, 2, 4, 1, 1, 1, 1, 1, 2, 4, 3, 1, 1, 1, 1],
        [1, 2, 4, 3, 1, 1, 1, 1, 13, 11, 2, 4, 1, 1, 1, 1],
    ] {
        let joint = f.estimate(Sample {
            revision: q.law,
            axes: &[w, x, y, z],
            counts: &counts,
        })?;
        assert_eq!(joint.len(), 4);
        for (risk, n) in joint.iter().zip([14, 13, 6, 7]) {
            assert!((risk - f64::from(n) / 40.0).abs() < 1e-12);
        }
    }
    Ok(())
}

#[test]
fn same_coordinates_cannot_replay_across_graph_or_projection_revisions()
-> Check {
    let [x, c, y] = ids()?;
    let study = x.study();
    let scope = study.scope();
    let g = graph(Family::Admg, &[x, c, y], Vec::new())?;
    let mut target = question(&g, x, y);
    // Keep the law fixed across projection changes to isolate the study pin.
    target.law = Revision::new(scope, 4, 1)?;
    let marginal = identify(&target)?;
    let q = ConditionalQuery {
        target,
        observed: BTreeMap::from([(c, 1)]),
    };
    let conditional = identify_conditional(&q)?;
    for (projection, graph_revision) in [(1, 2), (2, 1)] {
        let revised = Study::new(
            study.revision(),
            Revision::new(scope, 2, projection)?,
        )?;
        let a = VariableId::new(revised, x.key())?;
        let z = VariableId::new(revised, c.key())?;
        let b = VariableId::new(revised, y.key())?;
        let candidate = CandidateGraph::new(
            revised,
            Revision::new(scope, 3, graph_revision)?,
            Family::Admg,
            [a, z, b]
                .into_iter()
                .map(|v| Variable::new(v, Domain::Binary, Role::Observed))
                .collect::<Result<_, _>>()?,
            Vec::new(),
            Limits::default(),
        )?
        .validate()?;
        let mut next = question(&candidate, a, b);
        next.law = q.target.law;
        assert!(matches!(verify(&next, &marginal), Err(Error::InvalidProof)));
        let changed = ConditionalQuery {
            target: next,
            observed: BTreeMap::from([(z, 1)]),
        };
        assert!(matches!(
            verify_conditional(&changed, &conditional),
            Err(Error::InvalidProof)
        ));
        let fresh = identify_conditional(&changed)?;
        assert!(matches!(
            verify_conditional(&changed, &fresh)?,
            ConditionalVerified::Functional(_)
        ));
    }
    Ok(())
}
