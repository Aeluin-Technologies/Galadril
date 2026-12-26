//! One-step forward filtering under a declared binary switching model.
use amarth_graph::Domain;

use crate::{Error, Explanation, Mechanism};

/// Model specified in the dynamic hypothesis's assumptions for a single
/// admitted trajectory. Emission noise is conditionally independent of
/// history.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BinaryStep {
    /// Probability of state one at the previous tick given its available
    /// history.
    pub prior: f64,
    /// Probability of state one at this tick given previous state zero or
    /// one.
    pub transition: [f64; 2],
    /// Probability of a positive reading given current state zero or one.
    pub emission: [f64; 2],
}

/// Admitted reading at the current phenomenon tick.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reading {
    /// The design licenses a prediction-only step for a missing reading.
    IgnorableGap,
    /// Observed value with availability tick on the same clock.
    Observed {
        /// Binary measurement.
        value: bool,
        /// First time the observation was available to the model.
        recorded: i64,
    },
}

/// Conditional probabilities in the caller's declared state labeling.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Update {
    /// Predicted chance of a positive reading before this tick's update.
    pub predictive: f64,
    /// Filtered probability of state one given available measurements.
    pub posterior: f64,
}

fn validate(
    explanation: &Explanation<'_>,
    model: BinaryStep,
    reading: Reading,
) -> Result<(), Error> {
    let ids = explanation.variables();
    let [x, h, y] = ids;
    let binary = |id| {
        explanation
            .graph()
            .variable(id)
            .is_some_and(|v| v.domain() == Domain::Binary)
    };
    if explanation.mechanism() != Mechanism::Dynamic ||
        !ids.into_iter().all(binary) ||
        x.tick().and_then(|t| t.checked_add(1)) != h.tick() ||
        h.tick() != y.tick()
    {
        return Err(Error::InvalidDesign);
    }
    if let Reading::Observed { recorded, .. } = reading &&
        Some(recorded) != y.tick()
    {
        return Err(Error::InvalidDesign);
    }
    if !model
        .transition
        .into_iter()
        .chain(model.emission)
        .chain([model.prior])
        .all(|p| (0.0..=1.0).contains(&p))
    {
        return Err(Error::InvalidNumber);
    }
    Ok(())
}

// Divide before weighting so that a common subnormal scale cancels from
// the conditional probability. Restore it only for the marginal probability.
fn scaled_weights([zero, one]: [f64; 2], [a, b]: [f64; 2]) -> (f64, f64, f64) {
    let scale = a.max(b);
    if scale == 0. {
        return (0., 0., 0.);
    }
    (scale, zero * (a / scale), one * (b / scale))
}

fn marginal(states: [f64; 2], probabilities: [f64; 2]) -> f64 {
    let [a, b] = probabilities;
    let [zero, one] = states;
    if a.max(b).is_normal() {
        return (zero * a + one * b).min(1.);
    }
    let (scale, x, y) = scaled_weights(states, probabilities);
    scale * (x + y).min(1.)
}

/// Propagate a single adjacent-tick transition and condition only on a
/// same-tick reading. Represent longer gaps by explicit prediction-only steps.
/// Pass only pre-admitted data partitioned by subject, instrument and identity
/// draw.
///
/// # Errors
/// Rejects wrong motifs, nonbinary states, late readings, invalid
/// probabilities and observations with zero representable likelihood.
pub fn filter(
    explanation: &Explanation<'_>,
    model: BinaryStep,
    reading: Reading,
) -> Result<Update, Error> {
    validate(explanation, model, reading)?;
    let [a, b] = model.transition;
    let [c, d] = model.emission;
    let p = model.prior;
    let prior = [1. - p, p];
    let one = marginal(prior, [a, b]);
    let zero = marginal(prior, [1. - a, 1. - b]);
    let predictive = marginal([zero, one], [c, d]);
    let posterior = match reading {
        Reading::IgnorableGap => one,
        Reading::Observed { value, .. } => {
            let likelihood = if value { [c, d] } else { [1. - c, 1. - d] };
            let (_, negative, positive) =
                scaled_weights([zero, one], likelihood);
            let mass = positive + negative;
            if mass == 0. {
                return Err(Error::NoSupport);
            }
            positive / mass
        },
    };
    Ok(Update {
        predictive,
        posterior,
    })
}
