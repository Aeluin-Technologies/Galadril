//! Exact independent binomial oracles for the fixed-target confidence profile.
use amarth_graph::{Edge, GraphError};

use super::*;
use crate::tests::{graph, ids, question};
type Check = Result<(), Box<dyn std::error::Error>>;

fn fork() -> Result<CheckedGraph, GraphError> {
    let [a, w, y] = ids()?;
    let pin = a.study().revision();
    graph(
        Family::Dag,
        &[a, w, y],
        vec![
            Edge::directed(w, a, pin)?,
            Edge::directed(w, y, pin)?,
            Edge::directed(a, y, pin)?,
        ],
    )
}

fn trial(
    g: &CheckedGraph,
) -> Result<[Proof<'_>; 2], Box<dyn std::error::Error>> {
    let [a, _, y] = ids()?;
    let mut q = question(g, a, y);
    let treated = identify(&q)?;
    q.interventions.insert(a, 0);
    Ok([identify(&q)?, treated])
}

fn checked<'p, 'g>(proof: &'p Proof<'g>) -> Result<Functional<'p, 'g>, Error> {
    let Verified::Functional(f) = verify(&proof.query, proof)? else {
        return Err(Error::Unsupported);
    };
    Ok(f)
}

#[test]
fn target_weights_override_realized_stratum_frequencies() -> Check {
    let graph = fork()?;
    let [control, treatment] = trial(&graph)?;
    let axes = ids()?;
    let [_, w, _] = axes;
    let plan = IndependentTarget {
        revision: graph.study().revision(),
        parents: &[w],
        masses: &[3, 1],
        min_arm: 2,
        min_share_bps: 500,
    };
    let sample = Sample {
        revision: graph.study().projection(),
        axes: &axes,
        counts: &[75, 25, 25, 75, 25, 75, 75, 25],
    };
    let c = checked(&control)?;
    let t = checked(&treatment)?;
    let report = standardize(&c, &t, plan, sample)?;
    assert_eq!(report.control.risk.point, 0.375);
    assert_eq!(report.treatment.risk.point, 0.625);
    assert_eq!(report.difference.point, 0.25);
    assert!(report.difference.lower > 0.0 && report.difference.upper < 0.5);
    assert!((report.control.effective_units - 160.0).abs() < 1e-10);
    assert_eq!(report.control.largest_weight, 0.0075);
    assert_eq!(report.minimum_share, 0.5);
    assert_eq!(report.minimum_arm, 100);
    assert_eq!(report.plan.revision, plan.revision);
    Ok(())
}

#[test]
fn overlap_is_local_and_nonfinite_precision_is_never_claimed() -> Check {
    let g = fork()?;
    let [control, treatment] = trial(&g)?;
    let c = checked(&control)?;
    let t = checked(&treatment)?;
    let axes = ids()?;
    let [a, w, _] = axes;
    let mut plan = IndependentTarget {
        revision: g.study().revision(),
        parents: &[w],
        masses: &[1, 1],
        min_arm: 2,
        min_share_bps: 1000,
    };
    for counts in [
        [4, 4, 0, 0, 0, 0, 4, 4],
        [4, 4, 4, 4, 0, 1, 4, 4],
        [4, 4, 4, 4, 1, 1, 1, 1000],
    ] {
        let sample = Sample {
            revision: g.study().projection(),
            axes: &axes,
            counts: &counts,
        };
        assert_eq!(
            standardize(&c, &t, plan, sample).err(),
            Some(Error::NoSupport)
        );
    }
    let sample = Sample {
        revision: g.study().projection(),
        axes: &axes,
        counts: &[18, 0, 4, 4, 0, 2, 4, 4],
    };
    assert_eq!(c.estimate(sample), Err(Error::NoSupport));
    let report = standardize(&c, &t, plan, sample)?;
    assert_eq!(report.minimum_share, 0.1);
    assert!(report.treatment.risk.lower < report.treatment.risk.upper);
    assert_eq!(
        standardize(&c, &c, plan, sample).err(),
        Some(Error::Invalid)
    );
    let wrong = [a];
    plan.parents = &wrong;
    assert_eq!(
        standardize(&c, &t, plan, sample).err(),
        Some(Error::Invalid)
    );
    Ok(())
}

fn contains(interval: &Confidence, truth: f64) -> bool {
    interval.lower <= truth && truth <= interval.upper
}

// Count each of the 4^8 equally likely noise vectors by its number of
// successes. All arithmetic in the coverage numerator is integer.
fn binomial_counts(successes: u32, quarter_risk: u128) -> u128 {
    let choose = (1..=successes)
        .fold(1_u128, |n, i| n * u128::from(9 - i) / u128::from(i));
    choose *
        quarter_risk.pow(successes) *
        (4 - quarter_risk).pow(8 - successes)
}

#[test]
fn exact_conditional_joint_coverage_includes_constant_observed_arms() -> Check
{
    let g = fork()?;
    let [control, treatment] = trial(&g)?;
    let c = checked(&control)?;
    let t = checked(&treatment)?;
    let axes = ids()?;
    let [_, w, _] = axes;
    let plan = IndependentTarget {
        revision: g.study().revision(),
        parents: &[w],
        masses: &[3, 1],
        min_arm: 8,
        min_share_bps: 5000,
    };
    for (quarters, truth) in [
        ([1, 3, 3, 1], [0.375, 0.625, 0.25]),
        ([2; 4], [0.5, 0.5, 0.0]),
        ([3, 3, 1, 1], [0.75, 0.25, -0.5]),
    ] {
        let [p, q, r, s] = quarters;
        let [mu0, mu1, tau] = truth;
        let mut covered = 0_u128;
        let mut total = 0_u128;
        let mut sum = 0.0;
        let mut squared = 0.0;
        let mut width = 0.0;
        for code in 0_u32..9_u32.pow(4) {
            let i = code % 9;
            let j = code / 9 % 9;
            let k = code / 81 % 9;
            let l = code / 729;
            let weight = binomial_counts(i, p) *
                binomial_counts(j, q) *
                binomial_counts(k, r) *
                binomial_counts(l, s);
            let counts = [8 - i, i, 8 - j, j, 8 - k, k, 8 - l, l];
            let sample = Sample {
                revision: g.study().projection(),
                axes: &axes,
                counts: &counts,
            };
            let report = standardize(&c, &t, plan, sample)?;
            if contains(&report.control.risk, mu0) &&
                contains(&report.treatment.risk, mu1) &&
                contains(&report.difference, tau)
            {
                covered += weight;
            }
            total += weight;
            let error = report.difference.point - tau;
            sum += weight as f64 * error;
            squared += weight as f64 * error * error;
            width += weight as f64 *
                (report.difference.upper - report.difference.lower);
        }
        assert_eq!(total, 4_u128.pow(32));
        assert!(covered * 100 >= 95 * total);
        assert!(covered < total);
        let bias = sum / total as f64;
        assert!(bias.abs() < 1e-12);
        eprintln!(
            "quarters={quarters:?} covered={covered}/{total} bias={bias} rmse={} width={}",
            (squared / total as f64).sqrt(),
            width / total as f64
        );
    }
    Ok(())
}

#[test]
fn paired_query_scope_target_and_cancellation_are_enforced() -> Check {
    let g = fork()?;
    let [control, treatment] = trial(&g)?;
    let c = checked(&control)?;
    let t = checked(&treatment)?;
    let axes = ids()?;
    let [_, w, _] = axes;
    let plan = IndependentTarget {
        revision: g.study().revision(),
        parents: &[w],
        masses: &[3, 1],
        min_arm: 2,
        min_share_bps: 500,
    };
    let sample = Sample {
        revision: g.study().projection(),
        axes: &axes,
        counts: &[u32::MAX; 8],
    };
    let mut altered = t.query().clone();
    altered.premises = g.study().projection();
    let other = identify(&altered)?;
    assert_eq!(
        standardize(&c, &checked(&other)?, plan, sample).err(),
        Some(Error::Invalid)
    );
    let foreign = Revision::new(amarth_graph::Scope::new(8, 2, 3, 4)?, 1, 1)?;
    for invalid in [
        IndependentTarget {
            revision: foreign,
            ..plan
        },
        IndependentTarget { min_arm: 1, ..plan },
        IndependentTarget {
            masses: &[1, 0],
            ..plan
        },
        IndependentTarget {
            min_share_bps: 5001,
            ..plan
        },
    ] {
        assert_eq!(
            standardize(&c, &t, invalid, sample).err(),
            Some(Error::Invalid)
        );
    }
    let mut checks = 0;
    assert_eq!(
        standardize_while(&c, &t, plan, sample, || {
            checks += 1;
            checks < 3
        })
        .err(),
        Some(Error::Interrupted)
    );
    let report = standardize(&c, &t, plan, sample)?;
    assert_eq!(report.minimum_arm, 2 * u64::from(u32::MAX));
    assert_eq!(report.difference.point, 0.0);
    assert!(report.difference.standard_error > 0.0);
    Ok(())
}

#[test]
fn dense_intervention_profile_cost_and_shape() -> Check {
    use std::time::Instant;
    let [a, _, y] = ids()?;
    let pin = a.study().revision();
    for (n, repetitions) in [(3_u64, 2000_usize), (12, 128), (16, 32)] {
        let axes = (1..=n)
            .map(|i| VariableId::new(a.study(), i))
            .collect::<Result<Vec<_>, _>>()?;
        let parents = axes
            .iter()
            .copied()
            .filter(|&id| id != a && id != y)
            .collect::<Vec<_>>();
        let mut edges = parents
            .iter()
            .map(|&id| Edge::directed(id, a, pin))
            .collect::<Result<Vec<_>, _>>()?;
        edges.push(Edge::directed(a, y, pin)?);
        let g = graph(Family::Dag, &axes, edges)?;
        let [control, treatment] = trial(&g)?;
        let c = checked(&control)?;
        let t = checked(&treatment)?;
        let masses = vec![1; 1 << parents.len()];
        let plan = IndependentTarget {
            revision: pin,
            parents: &parents,
            masses: &masses,
            min_arm: 2,
            min_share_bps: 500,
        };
        let counts = vec![25; 1 << axes.len()];
        let sample = Sample {
            revision: g.study().projection(),
            axes: &axes,
            counts: &counts,
        };
        let mut elapsed = Vec::with_capacity(repetitions);
        let mut first = 0;
        for rep in 0..=repetitions {
            let start = Instant::now();
            let report =
                std::hint::black_box(standardize(&c, &t, plan, sample)?);
            assert_eq!(report.counts.len(), masses.len());
            assert_eq!(report.difference.point, 0.0);
            drop(report);
            let nanos = start.elapsed().as_nanos();
            if rep == 0 {
                first = nanos;
            } else {
                elapsed.push(nanos);
            }
        }
        elapsed.sort_unstable();
        let percentile =
            |p| elapsed.get((p * repetitions - 1) / 100).ok_or("percentile");
        eprintln!(
            "axes={n} reps={repetitions} first_ns={first} p50={} p95={} p99={} total_ns={}",
            percentile(50)?,
            percentile(95)?,
            percentile(99)?,
            elapsed.iter().sum::<u128>()
        );
    }
    Ok(())
}

#[test]
fn refusal_boundary_matches_all_binary_allocations_and_rejects_mixed_graphs()
-> Check {
    let [a, _, y] = ids()?;
    let pin = a.study().revision();
    let axes = [a, y];
    let g = graph(Family::Dag, &axes, vec![Edge::directed(a, y, pin)?])?;
    let [control, treatment] = trial(&g)?;
    let c = checked(&control)?;
    let t = checked(&treatment)?;
    let plan = IndependentTarget {
        revision: pin,
        parents: &[],
        masses: &[1],
        min_arm: 2,
        min_share_bps: 2500,
    };
    for n0 in 0..=10_u32 {
        for n1 in 0..=10_u32 {
            let counts = [n0, 0, 0, n1];
            let sample = Sample {
                revision: g.study().projection(),
                axes: &axes,
                counts: &counts,
            };
            let result = standardize(&c, &t, plan, sample);
            if n0 < 2 || n1 < 2 || n0 > 3 * n1 || n1 > 3 * n0 {
                assert_eq!(result.err(), Some(Error::NoSupport));
            } else {
                let report = result?;
                assert_eq!(report.difference.point, 1.0);
                assert!(report.difference.lower < 1.0);
                assert_eq!(report.difference.standard_error, 0.0);
            }
        }
    }
    let mixed = graph(Family::Admg, &axes, vec![Edge::directed(a, y, pin)?])?;
    let [control, treatment] = trial(&mixed)?;
    let sample = Sample {
        revision: g.study().projection(),
        axes: &axes,
        counts: &[1; 4],
    };
    assert_eq!(
        standardize(&checked(&control)?, &checked(&treatment)?, plan, sample)
            .err(),
        Some(Error::Unsupported)
    );
    Ok(())
}
