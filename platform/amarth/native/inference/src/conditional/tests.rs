//! Exact interventions, conditional recovery and proof mutations.
use amarth_graph::{
    CandidateGraph, Edge, Family, Limits, Scope, Study, Variable,
};

use super::*;

type Check = Result<(), Box<dyn std::error::Error>>;

fn study() -> Result<[VariableId; 3], amarth_graph::GraphError> {
    let s = Scope::new(1, 2, 3, 4)?;
    let study = Study::new(Revision::new(s, 1, 1)?, Revision::new(s, 2, 1)?)?;
    Ok([
        VariableId::new(study, 1)?,
        VariableId::new(study, 2)?,
        VariableId::new(study, 3)?,
    ])
}

fn model(edges: Vec<Edge>) -> Result<CheckedGraph, amarth_graph::GraphError> {
    let ids = study()?;
    let [a, _, _] = ids;
    CandidateGraph::new(
        a.study(),
        Revision::new(a.study().scope(), 3, 1)?,
        Family::Admg,
        ids.into_iter()
            .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
            .collect::<Result<_, _>>()?,
        edges,
        Limits::default(),
    )?
    .validate()
}

fn question(
    g: &CheckedGraph,
) -> Result<ConditionalQuery<'_>, amarth_graph::GraphError> {
    let [a, m, y] = study()?;
    Ok(ConditionalQuery {
        target: Query {
            graph: g,
            law: g.study().projection(),
            premises: g.study().revision(),
            interventions: BTreeMap::from([(a, 1)]),
            outcomes: Set::from([y]),
        },
        observed: BTreeMap::from([(m, 1)]),
    })
}

#[test]
fn failed_joint_does_not_obstruct_conditional_after_exchange() -> Check {
    let axes = study()?;
    let [a, m, y] = axes;
    let pin = a.study().revision();
    let g = model(vec![
        Edge::directed(a, m, pin)?,
        Edge::bidirected(a, m, pin)?,
        Edge::directed(m, y, pin)?,
    ])?;
    let q = question(&g)?;
    let mut joint = q.target.clone();
    joint.outcomes.insert(m);
    let joint_proof = identify(&joint)?;
    assert!(matches!(
        verify(&joint, &joint_proof)?,
        Verified::Obstruction(_)
    ));
    let proof = identify_conditional(&q)?;
    let ConditionalVerified::Functional(f) = verify_conditional(&q, &proof)?
    else {
        return Err("missed rule two".into());
    };
    assert_eq!(f.query(), &q);
    assert_eq!(f.exchanges(), &[m]);
    // M is a noisy copy of A and Y is a noisy copy of M.
    let sample = Sample {
        revision: q.target.law,
        axes: &axes,
        counts: &[32, 8, 2, 8, 8, 2, 8, 32],
    };
    let risks = f.estimate(sample)?;
    assert!((risks.get(1).ok_or("risk")? - 0.8).abs() < 1e-12);
    let mut altered = q.clone();
    altered.observed.insert(m, 0);
    assert!(matches!(
        verify_conditional(&altered, &proof),
        Err(Error::InvalidProof)
    ));
    Ok(())
}

#[test]
fn bidirected_link_blocks_exchange_but_joint_normalizes() -> Check {
    let axes = study()?;
    let [a, m, y] = axes;
    let pin = a.study().revision();
    let g = model(vec![
        Edge::directed(a, m, pin)?,
        Edge::bidirected(m, y, pin)?,
        Edge::directed(m, y, pin)?,
    ])?;
    let q = question(&g)?;
    let proof = identify_conditional(&q)?;
    let ConditionalVerified::Functional(f) = verify_conditional(&q, &proof)?
    else {
        return Err("missed joint".into());
    };
    assert!(f.exchanges().is_empty());
    let mut sample = Sample {
        revision: q.target.law,
        axes: &axes,
        counts: &[8, 2, 3, 7, 5, 5, 1, 9],
    };
    let risks = f.estimate(sample)?;
    assert!((risks.get(1).ok_or("risk")? - 0.9).abs() < 1e-12);
    sample.counts = &[8, 2, 3, 7, 5, 5, 0, 0];
    assert_eq!(f.estimate(sample), Err(Error::NoSupport));
    Ok(())
}

#[derive(Clone, Copy)]
enum CopySource {
    Action,
    Hidden,
}

// Each of the twenty noise assignments has equal population mass.
// The unrestricted class permits an unused M ↔ Y link. M is independent
// of the hidden bit U and the noise that flips the response.
fn conditional_laws(
    source: CopySource,
    action: u32,
    event: u32,
) -> Result<([u32; 8], (u32, u32)), &'static str> {
    let mut observed = [0; 8];
    let mut successes = 0;
    let mut support = 0;
    for u in 0_u32..2 {
        for m in 0_u32..2 {
            for noise in 0..5 {
                let response = |a| {
                    let bit = match source {
                        CopySource::Action => a,
                        CopySource::Hidden => u,
                    };
                    bit ^ u32::from(noise == 0)
                };
                let a = u;
                let slot = usize::try_from(4 * a + 2 * m + response(a))
                    .map_err(|_| "axis overflow")?;
                *observed.get_mut(slot).ok_or("invalid binary cell")? += 1;
                if m == event {
                    support += 1;
                    successes += response(action);
                }
            }
        }
    }
    Ok((observed, (successes, support)))
}

#[test]
fn conditional_obstruction_requires_maximal_exchanges_and_exact_premises()
-> Check {
    let [a, m, y] = study()?;
    let pin = a.study().revision();
    let g = model(vec![
        Edge::directed(a, y, pin)?,
        Edge::bidirected(a, y, pin)?,
        Edge::bidirected(m, y, pin)?,
    ])?;
    let mut q = question(&g)?;
    let proof = identify_conditional(&q)?;
    let ConditionalVerified::Obstruction(witness) =
        verify_conditional(&q, &proof)?
    else {
        return Err("missed conditional obstruction".into());
    };
    assert_eq!(witness.query(), &q);
    assert!(witness.joint().district().contains(&y));
    assert!(witness.exchanges().is_empty());
    let action = *witness
        .query()
        .target
        .interventions
        .get(&a)
        .ok_or("missing action")?;
    let event = *witness
        .query()
        .observed
        .get(&m)
        .ok_or("missing observation")?;
    let (direct, direct_risk) =
        conditional_laws(CopySource::Action, action, event)?;
    let (confounded, confounded_risk) =
        conditional_laws(CopySource::Hidden, action, event)?;
    assert_eq!(direct, [4, 1, 4, 1, 1, 4, 1, 4]);
    assert_eq!(direct, confounded);
    assert_eq!(direct_risk, (8, 10));
    assert_eq!(confounded_risk, (5, 10));
    q.target.premises = Revision::new(a.study().scope(), 1, 2)?;
    assert!(matches!(
        verify_conditional(&q, &proof),
        Err(Error::InvalidProof)
    ));
    q.observed.insert(m, 2);
    assert_eq!(identify_conditional(&q).err(), Some(Error::Invalid));
    Ok(())
}

#[test]
fn conditional_risks_match_the_intervened_scm_for_every_observed_level()
-> Check {
    let axes = study()?;
    let [a, m, y] = axes;
    let pin = a.study().revision();
    let mut identified = 0;
    let mut obstructed = 0;
    for mask in 0_u32..64 {
        let mut edges = Vec::new();
        for (i, (u, v)) in [(a, m), (a, y), (m, y)].into_iter().enumerate() {
            if mask & (1 << i) != 0 {
                edges.push(Edge::directed(u, v, pin)?);
            }
            if mask & (8 << i) != 0 {
                edges.push(Edge::bidirected(u, v, pin)?);
            }
        }
        let g = model(edges)?;
        let mut counts = [0_u32; 8];
        for noise in 0..512 {
            let [x, z, r] = crate::tests::responses(mask, noise, None);
            *counts
                .get_mut(usize::try_from(x * 4 + z * 2 + r)?)
                .ok_or("axis")? += 1;
        }
        for (t, &action) in axes.iter().enumerate() {
            for (s, &observed) in
                axes.iter().enumerate().filter(|(_, id)| **id != action)
            {
                let (r, &outcome) = axes
                    .iter()
                    .enumerate()
                    .find(|(i, _)| *i != t && *i != s)
                    .ok_or("outcome")?;
                for value in 0..=1 {
                    let mut q = question(&g)?;
                    q.target.interventions = BTreeMap::from([(action, 1)]);
                    q.target.outcomes = Set::from([outcome]);
                    q.observed = BTreeMap::from([(observed, value)]);
                    let proof = identify_conditional(&q)?;
                    let ConditionalVerified::Functional(f) =
                        verify_conditional(&q, &proof)?
                    else {
                        obstructed += 1;
                        continue;
                    };
                    let mut support = 0_u32;
                    let mut successes = 0_u32;
                    for noise in 0..512 {
                        let draw =
                            crate::tests::responses(mask, noise, Some((t, 1)));
                        if draw.get(s) == Some(&value) {
                            support += 1;
                            successes += draw.get(r).ok_or("risk")?;
                        }
                    }
                    assert!(support > 0);
                    let risks = f.estimate(Sample {
                        revision: q.target.law,
                        axes: &axes,
                        counts: &counts,
                    })?;
                    let expected = f64::from(successes) / f64::from(support);
                    assert!(
                        (risks.get(1).ok_or("missing risk")? - expected).abs() <
                            1e-12,
                        "mask {mask} treatment {t} event {s}={value}"
                    );
                    identified += 1;
                }
            }
        }
    }
    assert_eq!((identified, obstructed), (584, 184));
    Ok(())
}

#[test]
fn failed_separation_budget_never_licenses_exchange() -> Check {
    let ids = study()?;
    let [a, m, y] = ids;
    let g = CandidateGraph::new(
        a.study(),
        Revision::new(a.study().scope(), 3, 1)?,
        Family::Admg,
        ids.into_iter()
            .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
            .collect::<Result<_, _>>()?,
        vec![Edge::bidirected(m, y, a.study().revision())?],
        Limits {
            work: 0,
            ..Limits::default()
        },
    )?
    .validate()?;
    assert_eq!(
        identify_conditional(&question(&g)?).err(),
        Some(Error::Incomplete)
    );
    Ok(())
}

#[test]
fn rejected_exchange_mutations_include_missing_extra_and_duplicate_steps()
-> Check {
    let [a, m, y] = study()?;
    let pin = a.study().revision();
    let g = model(vec![
        Edge::directed(a, m, pin)?,
        Edge::bidirected(a, m, pin)?,
        Edge::directed(m, y, pin)?,
    ])?;
    let q = question(&g)?;
    let mut proof = identify_conditional(&q)?;
    proof.exchanges.push(m);
    assert!(matches!(
        verify_conditional(&q, &proof),
        Err(Error::InvalidProof)
    ));
    proof.exchanges.clear();
    let mut joint = q.target.clone();
    joint.outcomes.insert(m);
    proof.joint = identify(&joint)?;
    assert!(matches!(
        verify_conditional(&q, &proof),
        Err(Error::InvalidProof)
    ));

    let linked = model(vec![Edge::bidirected(m, y, pin)?])?;
    let q = question(&linked)?;
    let mut proof = identify_conditional(&q)?;
    proof.exchanges.push(m);
    assert!(matches!(
        verify_conditional(&q, &proof),
        Err(Error::InvalidProof)
    ));
    Ok(())
}

#[test]
fn equal_observational_laws_hide_different_mediator_risks() -> Check {
    // A=U. A noisy copy of A and a noisy copy of U agree observationally.
    // The intervention A=1 breaks the equality while Y still copies M.
    let mut observed = [0_u32; 8];
    let mut mediator_counts = Vec::new();
    for follows_action in [false, true] {
        let mut counts = [0_u32; 8];
        let mut exposed = 0;
        let mut successes = 0;
        for u in 0_usize..2 {
            for disturbance in 0..5 {
                for response in 0..5 {
                    let m = u ^ usize::from(disturbance == 0);
                    let y = m ^ usize::from(response == 0);
                    *counts.get_mut(4 * u + 2 * m + y).ok_or("axis")? += 1;
                    let intervened = if follows_action { 1 } else { u };
                    let exposed_m = intervened ^ usize::from(disturbance == 0);
                    if exposed_m == 1 {
                        exposed += 1;
                        successes += usize::from(response != 0);
                    }
                }
            }
        }
        if follows_action {
            assert_eq!(counts, observed);
        } else {
            observed = counts;
        }
        assert_eq!(5 * successes, 4 * exposed);
        mediator_counts.push(exposed);
    }
    assert_eq!(mediator_counts, [25, 40]);
    assert_eq!(observed, [16, 4, 1, 4, 4, 1, 4, 16]);
    Ok(())
}

#[test]
fn exchange_keeps_nonexchangeable_evidence_in_the_normalizer() -> Check {
    let [a, m, y] = study()?;
    let z = VariableId::new(a.study(), 4)?;
    let pin = a.study().revision();
    let axes = [a, m, y, z];
    let g = CandidateGraph::new(
        a.study(),
        Revision::new(a.study().scope(), 3, 1)?,
        Family::Admg,
        axes.into_iter()
            .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
            .collect::<Result<_, _>>()?,
        vec![
            Edge::directed(a, m, pin)?,
            Edge::bidirected(a, m, pin)?,
            Edge::directed(m, y, pin)?,
            Edge::bidirected(y, z, pin)?,
        ],
        Limits::default(),
    )?
    .validate()?;
    let mut q = question(&g)?;
    q.observed.insert(z, 0);
    let proof = identify_conditional(&q)?;
    let ConditionalVerified::Functional(f) = verify_conditional(&q, &proof)?
    else {
        return Err("missed partial exchange".into());
    };
    assert_eq!(f.exchanges(), &[m]);
    let counts = [8, 7, 2, 3, 2, 6, 8, 4, 8, 7, 2, 3, 2, 6, 8, 4];
    let sample = Sample {
        revision: q.target.law,
        axes: &axes,
        counts: &counts,
    };
    let risks = f.estimate(sample)?;
    assert!((risks.get(1).ok_or("risk")? - 0.8).abs() < 1e-12);
    assert_eq!(f.estimate_while(sample, || false), Err(Error::Interrupted));
    Ok(())
}

#[test]
fn retained_events_preserve_both_outcome_axes_in_canonical_order() -> Check {
    let [a, x, m] = study()?;
    let y = VariableId::new(a.study(), 4)?;
    let n = VariableId::new(a.study(), 5)?;
    let pin = a.study().revision();
    let graph = CandidateGraph::new(
        a.study(),
        Revision::new(a.study().scope(), 3, 1)?,
        Family::Admg,
        vec![
            Variable::new(a, Domain::Binary, Role::Observed)?,
            Variable::new(x, Domain::Binary, Role::Observed)?,
            Variable::new(m, Domain::Finite(3), Role::Observed)?,
            Variable::new(y, Domain::Binary, Role::Observed)?,
            Variable::new(n, Domain::Binary, Role::Observed)?,
        ],
        vec![Edge::bidirected(x, m, pin)?, Edge::bidirected(y, n, pin)?],
        Limits::default(),
    )?
    .validate()?;
    let mut q = question(&graph)?;
    q.target.outcomes = Set::from([x, y]);
    // Cells in (X, M, Y, N) order carry distinct weights 1 through 24.
    // Each row lists the four retained weights in (X, Y) order.
    for (middle, last, expected) in [
        (0, 0, [1, 3, 13, 15]),
        (0, 1, [2, 4, 14, 16]),
        (1, 0, [5, 7, 17, 19]),
        (1, 1, [6, 8, 18, 20]),
        (2, 0, [9, 11, 21, 23]),
        (2, 1, [10, 12, 22, 24]),
    ] {
        q.observed = BTreeMap::from([(m, middle), (n, last)]);
        let proof = identify_conditional(&q)?;
        let ConditionalVerified::Functional(f) =
            verify_conditional(&q, &proof)?
        else {
            return Err("unavailable joint".into());
        };
        assert!(f.exchanges().is_empty());
        let joint = (1..=24).map(|w| f64::from(w) / 300.0).collect();
        let actual = f.normalize(joint)?;
        let total = f64::from(expected.iter().sum::<i32>());
        assert_eq!(actual.len(), expected.len());
        for (probability, weight) in actual.into_iter().zip(expected) {
            assert!((probability - f64::from(weight) / total).abs() < 1e-12);
        }
    }
    Ok(())
}
