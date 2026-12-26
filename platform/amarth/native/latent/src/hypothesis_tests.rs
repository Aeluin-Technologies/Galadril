//! Distinguish opposite structural roles without manufacturing hidden
//! vertices.
use amarth_graph::{
    CandidateGraph, CheckedGraph, Domain, Edge, Family, Limits, Revision,
    Role, Scope, Study, Variable, VariableId,
};

use super::*;

type Test = Result<(), Box<dyn std::error::Error>>;

pub(super) fn study(
    tenant: u64,
    cut: u64,
) -> Result<Study, amarth_graph::GraphError> {
    let scope = Scope::new(tenant, 1, 1, 1)?;
    Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, cut)?)
}

pub(super) fn dag(
    s: Study,
    vertices: &[(VariableId, Role)],
    edges: &[(VariableId, VariableId)],
) -> Result<CheckedGraph, amarth_graph::GraphError> {
    let variables = vertices
        .iter()
        .map(|&(id, role)| Variable::new(id, Domain::Binary, role))
        .collect::<Result<Vec<_>, _>>()?;
    let arrows = edges
        .iter()
        .map(|&(p, c)| Edge::directed(p, c, s.revision()))
        .collect::<Result<Vec<_>, _>>()?;
    CandidateGraph::new(
        s,
        Revision::new(s.scope(), 3, 1)?,
        Family::Dag,
        variables,
        arrows,
        Limits::default(),
    )?
    .validate()
}

pub(super) fn evidence(
    s: Study,
) -> Result<Evidence, amarth_graph::GraphError> {
    Ok(Evidence {
        study: s,
        graph: Revision::new(s.scope(), 3, 1)?,
        assumptions: Revision::new(s.scope(), 4, 1)?,
        support: Revision::new(s.scope(), 5, 1)?,
        conflict: None,
        refuter: Revision::new(s.scope(), 6, 1)?,
        alternative: Alternative::MeasuredOnly,
        search: Search::Undistinguished(Revision::new(s.scope(), 7, 1)?),
    })
}

#[test]
fn mediator_and_confounder_are_not_exchangeable() -> Test {
    let s = study(1, 1)?;
    let [a, h, y] = [
        VariableId::new(s, 1)?,
        VariableId::new(s, 2)?,
        VariableId::new(s, 3)?,
    ];
    let variables =
        [(a, Role::Observed), (h, Role::Hidden), (y, Role::Observed)];
    for (first, accepted, rejected) in [
        ((a, h), Mechanism::Mediator, Mechanism::Confounder),
        ((h, a), Mechanism::Confounder, Mechanism::Mediator),
    ] {
        let graph = dag(s, &variables, &[first, (h, y)])?;
        let report = explain(&graph, [a, h, y], accepted, evidence(s)?)?;
        assert_eq!(report.mechanism(), accepted);
        assert_eq!(report.variables(), [a, h, y]);
        assert_eq!(report.graph().revision(), graph.revision());
        assert_eq!(report.evidence(), evidence(s)?);
        let mut stale = evidence(s)?;
        stale.graph = Revision::new(s.scope(), 3, 2)?;
        assert!(explain(&graph, [a, h, y], accepted, stale).is_err());
        assert_eq!(report.discriminator(), None);
        assert!(explain(&graph, [a, h, y], rejected, evidence(s)?).is_err());
    }
    Ok(())
}

#[test]
fn no_hidden_cause_from_a_residual_or_inclusion_collider() -> Test {
    let s = study(1, 1)?;
    let [a, h, y] = [
        VariableId::new(s, 1)?,
        VariableId::new(s, 2)?,
        VariableId::new(s, 3)?,
    ];
    let graph = dag(s, &[(a, Role::Observed), (y, Role::Observed)], &[])?;
    assert!(
        explain(&graph, [a, h, y], Mechanism::CommonFactor, evidence(s)?)
            .is_err()
    );
    let selected = dag(
        s,
        &[
            (a, Role::Observed),
            (h, Role::Selection),
            (y, Role::Observed),
        ],
        &[(a, h), (y, h)],
    )?;
    let mut basis = evidence(s)?;
    basis.search = Search::Proposed(Revision::new(s.scope(), 8, 1)?);
    let report = explain(&selected, [a, h, y], Mechanism::Inclusion, basis)?;
    assert_eq!(report.discriminator(), Some(Discriminator::SamplingFrame));
    assert!(
        explain(&selected, [a, h, y], Mechanism::Confounder, basis).is_err()
    );
    for stale in [study(2, 1)?, study(1, 2)?] {
        assert!(
            explain(
                &selected,
                [a, h, y],
                Mechanism::Inclusion,
                evidence(stale)?
            )
            .is_err()
        );
        assert!(
            explain(
                &selected,
                [a, h, VariableId::new(stale, 3)?],
                Mechanism::Inclusion,
                basis
            )
            .is_err()
        );
    }
    basis.conflict = Some(study(2, 1)?.revision());
    assert!(
        explain(&selected, [a, h, y], Mechanism::Inclusion, basis).is_err()
    );
    Ok(())
}

#[test]
fn reflective_measurement_is_not_an_observed_score() -> Test {
    let s = study(1, 1)?;
    let [a, h, y] = [
        VariableId::new(s, 1)?,
        VariableId::new(s, 2)?,
        VariableId::new(s, 3)?,
    ];
    let mut basis = evidence(s)?;
    basis.alternative = Alternative::SensorDrift;
    basis.search = Search::Proposed(Revision::new(s.scope(), 8, 1)?);
    for role in [Role::Observed, Role::Proxy] {
        let graph = dag(
            s,
            &[(a, role), (h, Role::Hidden), (y, role)],
            &[(h, a), (h, y)],
        )?;
        let report =
            explain(&graph, [a, h, y], Mechanism::CommonFactor, basis)?;
        assert_eq!(
            report.discriminator(),
            Some(Discriminator::IndependentInstrument)
        );
        assert_eq!(
            explain(&graph, [a, h, y], Mechanism::Measurement, basis).is_ok(),
            role == Role::Proxy
        );
        assert!(
            explain(&graph, [a, h, a], Mechanism::CommonFactor, basis)
                .is_err()
        );
    }
    Ok(())
}

#[test]
fn effect_modification_needs_baseline_and_regime_needs_context() -> Test {
    let s = study(1, 1)?;
    let [x, h, y] = [
        VariableId::new(s, 1)?.at(1),
        VariableId::new(s, 2)?,
        VariableId::new(s, 3)?.at(2),
    ];
    for tick in [0, 1, 2] {
        let h = h.at(tick);
        for role in [Role::Hidden, Role::Context] {
            let graph = dag(
                s,
                &[(x, Role::Observed), (h, role), (y, Role::Observed)],
                &[(x, y), (h, y)],
            )?;
            assert_eq!(
                explain(&graph, [x, h, y], Mechanism::Moderator, evidence(s)?)
                    .is_ok(),
                role == Role::Hidden && tick < 1
            );
            assert_eq!(
                explain(&graph, [x, h, y], Mechanism::Regime, evidence(s)?)
                    .is_ok(),
                role == Role::Context
            );
        }
    }
    Ok(())
}

#[test]
fn forward_update_respects_labels_late_observations_and_missingness() -> Test {
    let s = study(1, 1)?;
    let x = VariableId::new(s, 1)?.at(1);
    let h = x.at(2);
    let y = VariableId::new(s, 2)?.at(2);
    let graph = dag(
        s,
        &[(x, Role::Hidden), (h, Role::Hidden), (y, Role::Proxy)],
        &[(x, h), (h, y)],
    )?;
    let dynamics =
        explain(&graph, [x, h, y], Mechanism::Dynamic, evidence(s)?)?;
    let model = BinaryStep {
        prior: 0.25,
        transition: [0.25, 0.75],
        emission: [0.25, 0.75],
    };
    let swapped = BinaryStep {
        prior: 0.75,
        transition: [0.25, 0.75],
        emission: [0.75, 0.25],
    };
    for value in [true, false] {
        let reading = Reading::Observed { value, recorded: 2 };
        let update = filter(&dynamics, model, reading)?;
        let other = filter(&dynamics, swapped, reading)?;
        assert!((update.posterior + other.posterior - 1.).abs() < 1e-14);
        assert_eq!(update.predictive, other.predictive);
        assert!(
            (update.posterior - if value { 9. / 14. } else { 1. / 6. }).abs() <
                1e-14
        );
        assert_eq!(
            filter(&dynamics, model, Reading::Observed { value, recorded: 3 }),
            Err(Error::InvalidDesign)
        );
    }
    let missing = filter(&dynamics, model, Reading::IgnorableGap)?;
    assert_eq!(missing.posterior, 0.375);
    assert_eq!(missing.predictive, 0.4375);
    let reading = Reading::Observed {
        value: true,
        recorded: 2,
    };
    assert_eq!(
        filter(
            &dynamics,
            BinaryStep {
                emission: [0.; 2],
                ..model
            },
            reading
        ),
        Err(Error::NoSupport)
    );
    assert_eq!(
        filter(
            &dynamics,
            BinaryStep {
                prior: f64::NAN,
                ..model
            },
            reading
        ),
        Err(Error::InvalidNumber)
    );
    Ok(())
}

#[test]
fn forward_update_preserves_subnormal_likelihood_ratios() -> Test {
    let s = study(1, 1)?;
    let x = VariableId::new(s, 1)?.at(1);
    let h = x.at(2);
    let y = VariableId::new(s, 2)?.at(2);
    let graph = dag(
        s,
        &[(x, Role::Hidden), (h, Role::Hidden), (y, Role::Proxy)],
        &[(x, h), (h, y)],
    )?;
    let dynamics =
        explain(&graph, [x, h, y], Mechanism::Dynamic, evidence(s)?)?;
    let reading = Reading::Observed {
        value: true,
        recorded: 2,
    };
    let tiny = f64::from_bits(1);
    for (prior, emission, expected) in [
        (0.25, [tiny; 2], 0.25),
        (0.5, [tiny; 2], 0.5),
        (0.25, [tiny, 3. * tiny], 0.5),
        (0.25, [2. * tiny, tiny], 1. / 7.),
    ] {
        let model = BinaryStep {
            prior,
            transition: [0., 1.],
            emission,
        };
        let update = filter(&dynamics, model, reading)?;
        assert_eq!(update.posterior, expected);
        assert!(update.predictive >= tiny);
    }
    Ok(())
}

#[test]
fn forward_update_cannot_drop_reachable_state_mass() -> Test {
    let s = study(1, 1)?;
    let x = VariableId::new(s, 1)?.at(1);
    let h = x.at(2);
    let y = VariableId::new(s, 2)?.at(2);
    let graph = dag(
        s,
        &[(x, Role::Hidden), (h, Role::Hidden), (y, Role::Proxy)],
        &[(x, h), (h, y)],
    )?;
    let dynamics =
        explain(&graph, [x, h, y], Mechanism::Dynamic, evidence(s)?)?;
    let reading = Reading::Observed {
        value: true,
        recorded: 2,
    };
    let m = f64::from_bits(1);
    for (prior, transition, emission) in [
        (m, [0., 0.5], [m, 1.]),
        (m, [1., 0.5], [1., m]),
        (m, [0., 0.75], [m, 1.]),
        (0.25, [0., 1.], [1., m]),
        (0.5, [0., 1.], [m, 1.]),
    ] {
        let model = BinaryStep {
            prior,
            transition,
            emission,
        };
        assert_eq!(
            filter(&dynamics, model, reading),
            Err(Error::PrecisionLoss)
        );
    }
    let model = BinaryStep {
        prior: m,
        transition: [1., 0.],
        emission: [1., 1.],
    };
    assert_eq!(
        filter(&dynamics, model, Reading::IgnorableGap),
        Err(Error::PrecisionLoss)
    );
    for prior in [0., 1.] {
        let certain = BinaryStep {
            prior,
            transition: [0., 1.],
            emission: [1., 1.],
        };
        assert_eq!(filter(&dynamics, certain, reading)?.posterior, prior);
    }
    Ok(())
}
