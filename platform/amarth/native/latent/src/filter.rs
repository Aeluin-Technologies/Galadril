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

// A scalar returned to the caller might be used as the next prior. Compare
// its reconstructed complement with the independently evaluated other tail.
// Reserve 32 units of relative roundoff for this bounded one-step calculation.
fn scalar([zero, one]: [f64; 2]) -> Result<f64, Error> {
    if ((1. - one) - zero).abs() > 32. * f64::EPSILON * zero {
        return Err(Error::PrecisionLoss);
    }
    Ok(one)
}

fn predict(states: [f64; 2], [c, d]: [f64; 2]) -> Result<f64, Error> {
    let [zero, one] = states;
    let scale = c.max(d);
    let probability = if scale.is_subnormal() {
        scale * marginal(states, [c / scale, d / scale])?
    } else {
        marginal(states, [c, d])?
    };
    if probability == 0. && ((zero > 0. && c > 0.) || (one > 0. && d > 0.)) {
        return Err(Error::PrecisionLoss);
    }
    Ok(probability)
}

fn condition(
    [zero, one]: [f64; 2],
    [a, b]: [f64; 2],
) -> Result<[f64; 2], Error> {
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
    let posterior = [negative / mass, positive / mass];
    if mass != 1. && posterior.into_iter().any(f64::is_subnormal) {
        return Err(Error::PrecisionLoss);
    }
    Ok(posterior)
}

// Keep each tail independently. In particular a rounded probability of
// one does not imply its counterpart is zero.
pub(super) struct PairedUpdate {
    pub(super) predictive: [f64; 2],
    pub(super) posterior: [f64; 2],
}

pub(super) fn advance(
    explanation: &Explanation<'_>,
    model: BinaryStep,
    prior: [f64; 2],
    reading: Reading,
) -> Result<PairedUpdate, Error> {
    validate(explanation, model, reading)?;
    let [a, b] = model.transition;
    let [c, d] = model.emission;
    let one = marginal(prior, [a, b])?;
    let zero = marginal(prior, [1. - a, 1. - b])?;
    let states = [zero, one];
    let predictive =
        [predict(states, [1. - c, 1. - d])?, predict(states, [c, d])?];
    let posterior = match reading {
        Reading::IgnorableGap => states,
        Reading::Observed { value, .. } => {
            let likelihood = if value { [c, d] } else { [1. - c, 1. - d] };
            condition(states, likelihood)?
        },
    };
    Ok(PairedUpdate {
        predictive,
        posterior,
    })
}

/// Propagate a single adjacent-tick transition and condition only on a
/// same-tick reading. Represent longer gaps by explicit prediction-only steps.
/// Pass only pre-admitted data partitioned by subject, instrument and identity
/// draw.
///
/// # Errors
/// Rejects wrong motifs, nonbinary states, late readings, invalid
/// probabilities and observations with zero likelihood. Returns
/// [Error::PrecisionLoss] if a nontrivial product or normalization
/// underflows or an output
/// would lose more than 32 times machine epsilon in relative precision
/// when reconstructing the other tail.
pub fn filter(
    explanation: &Explanation<'_>,
    model: BinaryStep,
    reading: Reading,
) -> Result<Update, Error> {
    let update =
        advance(explanation, model, [1. - model.prior, model.prior], reading)?;
    Ok(Update {
        predictive: scalar(update.predictive)?,
        posterior: scalar(update.posterior)?,
    })
}
