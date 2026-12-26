//! Exhaustive reference probabilities for synthetic short trajectories.
use amarth_graph::{CheckedGraph, Role, VariableId};

use crate::hypothesis_tests::{dag, evidence, study};
use crate::*;

type Test = Result<(), Box<dyn std::error::Error>>;

fn trajectory()
-> Result<(CheckedGraph, [VariableId; 3], Evidence), amarth_graph::GraphError>
{
    let s = study(1, 1)?;
    let h = VariableId::new(s, 1)?;
    let y = VariableId::new(s, 2)?;
    let mut vertices = vec![(h.at(0), Role::Hidden)];
    let mut edges = Vec::new();
    for t in 1..=4 {
        vertices.extend([(h.at(t), Role::Hidden), (y.at(t), Role::Proxy)]);
        edges.extend([(h.at(t - 1), h.at(t)), (h.at(t), y.at(t))]);
    }
    let mut basis = evidence(s)?;
    basis.alternative = Alternative::SensorDrift;
    basis.search = Search::Proposed(s.revision());
    Ok((
        dag(s, &vertices, &edges)?,
        [h.at(0), h.at(1), y.at(1)],
        basis,
    ))
}

fn reading(sensor: VariableId, tick: i64, value: Option<bool>) -> Sample {
    Sample {
        sensor: sensor.at(tick),
        reading: value.map_or(Reading::IgnorableGap, |value| {
            Reading::Observed {
                value,
                recorded: tick,
            }
        }),
    }
}

#[test]
fn transition_and_sensor_changes_can_produce_identical_records() -> Test {
    let (graph, ids, basis) = trajectory()?;
    let [_, _, y] = ids;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let plan = RegimePlan {
        baseline: BinaryStep {
            prior: 0.,
            transition: [0., 1.],
            emission: [0., 1.],
        },
        changed_transition: [1., 1.],
        changed_emission: [1., 0.],
    };
    let samples = [reading(y, 1, Some(true)), reading(y, 2, Some(true))];
    let report = compare_regimes(&start, plan, &samples)?;
    assert_eq!(report.stationary, Score::Refuted { tick: 1 });
    assert_eq!(report.transition_change, Score::MeanBrier(0.));
    assert_eq!(report.sensor_change, report.transition_change);
    let incompatible = [reading(y, 1, Some(true)), reading(y, 2, Some(false))];
    let report = compare_regimes(&start, plan, &incompatible)?;
    assert_eq!(report.sensor_change, Score::Refuted { tick: 2 });
    assert_eq!(report.transition_change, report.sensor_change);
    Ok(())
}

// Sum complete latent paths directly. All probabilities use denominator
// four, so numerator products fit u32 for these four-step fixtures.
fn oracle(
    samples: &[Sample],
    transition: [u32; 2],
    emission: [u32; 2],
) -> f64 {
    let prob = |[a, b]: [u32; 2], state: u32| if state == 0 { a } else { b };
    let mut loss = 0.;
    let mut observed = 0.;
    for (end, current) in samples.iter().enumerate() {
        let Reading::Observed { value, .. } = current.reading else {
            continue;
        };
        let mut total = 0_u32;
        let mut hit = 0_u32;
        for path in 0..(1_u32 << (end + 2)) {
            let mut last = path & 1;
            let mut weight = if last == 0 { 3 } else { 1 };
            for (i, sample) in samples.iter().take(end + 1).enumerate() {
                let next = (path >> (i + 1)) & 1;
                let chance = prob(transition, last);
                weight *= if next == 1 { chance } else { 4 - chance };
                if i < end &&
                    let Reading::Observed { value: past, .. } =
                        sample.reading
                {
                    let event = prob(emission, next);
                    weight *= if past { event } else { 4 - event };
                }
                last = next;
            }
            total += weight * 4;
            hit += weight * prob(emission, last);
        }
        let p = f64::from(hit) / f64::from(total);
        let error = if value { 1. - p } else { p };
        loss += error * error;
        observed += 1.;
    }
    loss / observed
}

#[test]
fn online_predictions_match_exhaustive_joint_laws() -> Test {
    let (graph, ids, basis) = trajectory()?;
    let [_, _, y] = ids;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let plan = RegimePlan {
        baseline: BinaryStep {
            prior: 0.25,
            transition: [0.25, 0.75],
            emission: [0.25, 0.75],
        },
        changed_transition: [0.5, 0.25],
        changed_emission: [0.5, 0.75],
    };
    for mut code in 1..81 {
        let samples: Vec<_> = (1..=4)
            .map(|tick| {
                let symbol = code % 3;
                code /= 3;
                reading(y, tick, (symbol != 0).then_some(symbol == 2))
            })
            .collect();
        let report = compare_regimes(&start, plan, &samples)?;
        for (result, transition, emission) in [
            (report.stationary, [1, 3], [1, 3]),
            (report.transition_change, [2, 1], [1, 3]),
            (report.sensor_change, [1, 3], [2, 3]),
        ] {
            let Score::MeanBrier(score) = result else {
                return Err(Error::NoSupport.into());
            };
            assert!(
                (score - oracle(&samples, transition, emission)).abs() < 1e-14
            );
        }
    }
    Ok(())
}

#[test]
fn comparison_rejects_splices_gaps_and_late_data_even_after_refutation() -> Test
{
    let (graph, ids, basis) = trajectory()?;
    let [_, _, y] = ids;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let plan = RegimePlan {
        baseline: BinaryStep {
            prior: 0.,
            transition: [0., 1.],
            emission: [0., 0.],
        },
        changed_transition: [0., 0.],
        changed_emission: [0., 0.],
    };
    let first = reading(y, 1, Some(true));
    let foreign = VariableId::new(study(2, 1)?, y.key())?;
    for malformed in [
        first,
        reading(y, 3, None),
        reading(foreign, 2, Some(false)),
        Sample {
            sensor: y.at(2),
            reading: Reading::Observed {
                value: false,
                recorded: 3,
            },
        },
    ] {
        assert_eq!(
            compare_regimes(&start, plan, &[first, malformed]),
            Err(Error::InvalidDesign)
        );
    }
    assert_eq!(
        compare_regimes(&start, plan, &[reading(y, 1, None)]),
        Err(Error::InvalidDesign)
    );
    assert_eq!(
        compare_regimes(&start, plan, &vec![first; 129]),
        Err(Error::InvalidDesign)
    );
    let blocked = explain(
        &graph,
        ids,
        Mechanism::Dynamic,
        Evidence {
            search: Search::Undistinguished(basis.assumptions),
            ..basis
        },
    )?;
    assert_eq!(
        compare_regimes(&blocked, plan, &[first]),
        Err(Error::InvalidDesign)
    );
    Ok(())
}

#[test]
fn numerical_failure_does_not_falsify_a_model() -> Test {
    let (graph, ids, basis) = trajectory()?;
    let [_, _, y] = ids;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let m = f64::from_bits(1);
    let plan = RegimePlan {
        baseline: BinaryStep {
            prior: m,
            transition: [0., 0.5],
            emission: [m, 1.],
        },
        changed_transition: [0., 0.],
        changed_emission: [0., 0.],
    };
    assert_eq!(
        compare_regimes(&start, plan, &[reading(y, 1, Some(true))]),
        Err(Error::PrecisionLoss)
    );
    let tiny_score = RegimePlan {
        baseline: BinaryStep {
            prior: 0.5,
            transition: [0., 1.],
            emission: [m, m],
        },
        ..plan
    };
    assert_eq!(
        compare_regimes(&start, tiny_score, &[reading(y, 1, Some(false))]),
        Err(Error::PrecisionLoss)
    );
    Ok(())
}

#[test]
fn binary_regime_laws_must_account_for_all_parents() -> Test {
    let (_, ids, basis) = trajectory()?;
    let [x, h, y] = ids;
    let context = VariableId::new(basis.study, 3)?.at(1);
    let plan = RegimePlan {
        baseline: BinaryStep {
            prior: 0.5,
            transition: [0., 1.],
            emission: [0., 1.],
        },
        changed_transition: [0., 0.],
        changed_emission: [0., 0.],
    };
    for child in [h, y] {
        let graph = dag(
            basis.study,
            &[
                (x, Role::Hidden),
                (h, Role::Hidden),
                (y, Role::Proxy),
                (context, Role::Context),
            ],
            &[(x, h), (h, y), (context, child)],
        )?;
        let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
        assert!(matches!(
            compare_regimes(&start, plan, &[reading(y, 1, Some(true))]),
            Err(Error::InvalidDesign)
        ));
    }
    Ok(())
}

#[test]
fn rare_state_recovery_matches_two_complete_constant_paths() -> Test {
    let (graph, ids, basis) = trajectory()?;
    let [_, _, y] = ids;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let u = f64::EPSILON / 2.;
    let prior = 1. - 2. * u;
    let [a, b] = [0.7, 1. - u];
    let baseline = BinaryStep {
        prior,
        transition: [0., 1.],
        emission: [a, b],
    };
    let plan = RegimePlan {
        baseline,
        changed_transition: baseline.transition,
        changed_emission: baseline.emission,
    };
    let samples = [
        reading(y, 1, Some(true)),
        reading(y, 2, Some(false)),
        reading(y, 3, Some(true)),
    ];
    // Identity transitions admit exactly two paths. Compute joint prefix
    // probabilities without reconstructing any posterior complement.
    let first = (1. - prior) * a + prior * b;
    let first_two = (1. - prior) * a * (1. - a) + prior * b * (1. - b);
    let all = (1. - prior) * a * (1. - a) * a + prior * b * (1. - b) * b;
    let third = all / first_two;
    let expected = ((1. - first).powi(2) +
        (1. - first_two / first).powi(2) +
        (1. - third).powi(2)) /
        3.;
    let report = compare_regimes(&start, plan, &samples)?;
    let Score::MeanBrier(score) = report.stationary else {
        return Err(Error::NoSupport.into());
    };
    assert!(
        (score - expected).abs() < 1e-14,
        "score={score}, expected={expected}, third={third}"
    );
    assert_eq!(
        filter(
            &start,
            baseline,
            Reading::Observed {
                value: true,
                recorded: 1
            }
        ),
        Err(Error::PrecisionLoss)
    );
    Ok(())
}

#[test]
fn normalization_cannot_round_a_rare_state_before_feedback() -> Test {
    let (graph, ids, basis) = trajectory()?;
    let start = explain(&graph, ids, Mechanism::Dynamic, basis)?;
    let m = f64::from_bits(1);
    let model = BinaryStep {
        prior: m,
        transition: [0., 1.],
        emission: [0.7, 1.],
    };
    let event = Reading::Observed {
        value: true,
        recorded: 1,
    };
    assert_eq!(filter(&start, model, event), Err(Error::PrecisionLoss));
    let uninformative = BinaryStep {
        emission: [0.7, 0.7],
        ..model
    };
    assert_eq!(filter(&start, uninformative, event)?.posterior, m);
    Ok(())
}
