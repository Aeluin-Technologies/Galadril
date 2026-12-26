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

// A rounded subnormal contribution can dominate after conditioning even
// when other terms appear negligible. Multiplication by zero or one is exact.
fn contribution(p: f64, q: f64) -> Result<f64, Error> {
    let value = p * q;
    if p > 0. && q > 0. && p < 1. && q < 1. && value < f64::MIN_POSITIVE {
        return Err(Error::PrecisionLoss);
    }
    Ok(value)
}

fn marginal([zero, one]: [f64; 2], [a, b]: [f64; 2]) -> Result<f64, Error> {
    if a == b {
        return Ok(a);
    }
    Ok((contribution(zero, a)? + contribution(one, b)?).min(1.))
}

// An endpoint carried to the next tick would permanently discard support
// for the other state. Only a genuine zero mass licenses such an endpoint.
fn preserve_support(
    probability: f64,
    zero_possible: bool,
    one_possible: bool,
) -> Result<f64, Error> {
    if (probability == 1. && zero_possible) ||
        (probability == 0. && one_possible)
    {
        return Err(Error::PrecisionLoss);
    }
    Ok(probability)
}

fn predict(states: [f64; 2], [c, d]: [f64; 2]) -> Result<f64, Error> {
    let [zero, one] = states;
    let scale = c.max(d);
    let probability = if scale.is_subnormal() {
        scale * marginal(states, [c / scale, d / scale])?
    } else {
        marginal(states, [c, d])?
    };
    preserve_support(
        probability,
        (zero > 0. && c < 1.) || (one > 0. && d < 1.),
        (zero > 0. && c > 0.) || (one > 0. && d > 0.),
    )
}

fn condition([zero, one]: [f64; 2], [a, b]: [f64; 2]) -> Result<f64, Error> {
    let scale = a.max(b);
    if scale == 0. {
        return Err(Error::NoSupport);
    }
    let negative = contribution(zero, a / scale)?;
    let positive = contribution(one, b / scale)?;
    let mass = positive + negative;
    if mass == 0. {
        return Err(Error::NoSupport);
    }
    preserve_support(positive / mass, negative > 0., positive > 0.)
}

/// Propagate a single adjacent-tick transition and condition only on a
/// same-tick reading. Represent longer gaps by explicit prediction-only steps.
/// Pass only pre-admitted data partitioned by subject, instrument and identity
/// draw.
///
/// # Errors
/// Rejects wrong motifs, nonbinary states, late readings, invalid
/// probabilities and observations with zero likelihood. Returns
/// [Error::PrecisionLoss] if a nontrivial product underflows or an output
/// would erase positive support for either outcome.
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
    let one = marginal(prior, [a, b])?;
    let zero = marginal(prior, [1. - a, 1. - b])?;
    let states = [zero, one];
    let predictive = predict(states, [c, d])?;
    let posterior = match reading {
        Reading::IgnorableGap => preserve_support(one, zero > 0., one > 0.)?,
        Reading::Observed { value, .. } => {
            let likelihood = if value { [c, d] } else { [1. - c, 1. - d] };
            condition(states, likelihood)?
        },
    };
    Ok(Update {
        predictive,
        posterior,
    })
}
