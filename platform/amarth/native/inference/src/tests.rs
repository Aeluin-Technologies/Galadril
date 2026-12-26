//! Counterexamples and independently tabulated intervention laws.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{
    CandidateGraph, Domain, Edge, Family, GraphError, Limits, Revision, Role,
    Scope, Study, Variable, VariableId,
};

use super::*;

type Check = Result<(), Box<dyn std::error::Error>>;

fn ids() -> Result<[VariableId; 3], GraphError> {
    let scope = Scope::new(1, 2, 3, 4)?;
    let study =
        Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)?;
    Ok([
        VariableId::new(study, 1)?,
        VariableId::new(study, 2)?,
        VariableId::new(study, 3)?,
    ])
}

fn graph(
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

fn question(g: &CheckedGraph, a: VariableId, y: VariableId) -> Query<'_> {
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
    assert!(matches!(verify(&q, &proof)?, Verified::Obstruction(_)));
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

fn responses(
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
        if let Some((target, value)) = assigned
            && target == axis
        {
            return value;
        }
        u32::from(((noise >> (2 * axis)) & 3) < 1 + parents % 3)
    };
    let a = draw(0, shared(0) + shared(1));
    let m = draw(1, shared(0) + shared(2) + (model & 1) * a);
    let y = draw(
        2,
        shared(1)
            + shared(2)
            + ((model >> 1) & 1) * a
            + ((model >> 2) & 1) * m,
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
                                    .get(target)
                                    == Some(&1)
                            })
                            .count();
                        let expected =
                            f64::from(u32::try_from(successes)?) / 512.0;
                        assert!(
                            (result.get(1).ok_or("risk")? - expected).abs()
                                < 1e-12,
                            "model {model} action {axis} outcome {target}"
                        );
                        verified += 1;
                    },
                }
            }
        }
    }
    assert_eq!(verified + blocked, 384);
    assert!(verified > 0 && blocked > 0);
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
