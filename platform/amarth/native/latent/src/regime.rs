//! Compare a prespecified mechanism break against drift and stationarity.
use amarth_graph::{Domain, VariableId};

use crate::filter::advance;
use crate::{
    Alternative, BinaryStep, Error, Evidence, Explanation, Mechanism, Reading,
    Search, explain,
};

/// One held-out measurement slot, including explicit ignorable gaps.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Sample {
    /// Instrument occurrence at its phenomenon tick.
    pub sensor: VariableId,
    /// Reading known at that tick, or a gap.
    pub reading: Reading,
}

/// Three laws frozen at the training cutoff in the assumptions manifest.
/// The external change schedule starts at the first confirmation tick.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct RegimePlan {
    /// Training-end filtered state and stationary law.
    pub baseline: BinaryStep,
    /// Replace only the transition law for the process-change hypothesis.
    pub changed_transition: [f64; 2],
    /// Replace only the emission law for the sensor-change hypothesis.
    pub changed_emission: [f64; 2],
}

/// A predictive assessment, independent of causal identification.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Score {
    /// Mean squared probability error on observed slots, before conditioning.
    MeanBrier(f64),
    /// First observed event with zero probability under this model.
    Refuted {
        /// Phenomenon tick of the incompatible reading.
        tick: i64,
    },
}

/// Paired diagnostics. Equal scores alone do not establish equivalence.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Comparison {
    /// Study, graph and premise bindings for the comparison.
    pub evidence: Evidence,
    /// Initial state, next state and first measured occurrence.
    pub start: [VariableId; 3],
    /// Frozen competing laws.
    pub plan: RegimePlan,
    /// Admitted slots with observations, excluding gaps.
    pub observed: u32,
    /// Training law carried forward unchanged.
    pub stationary: Score,
    /// Change to the hidden transition process only.
    pub transition_change: Score,
    /// Change to the measurement process only.
    pub sensor_change: Score,
}

struct Forecast {
    model: BinaryStep,
    prior: [f64; 2],
    loss: f64,
    refuted: Option<i64>,
}

impl Forecast {
    fn new(model: BinaryStep) -> Self {
        Self {
            model,
            prior: [1. - model.prior, model.prior],
            loss: 0.,
            refuted: None,
        }
    }

    fn advance(
        &mut self,
        step: &Explanation<'_>,
        reading: Reading,
        tick: i64,
    ) -> Result<(), Error> {
        if self.refuted.is_some() {
            return Ok(());
        }
        let update = match advance(step, self.model, self.prior, reading) {
            Ok(update) => update,
            Err(Error::NoSupport) => {
                self.refuted = Some(tick);
                return Ok(());
            },
            Err(error) => return Err(error),
        };
        self.prior = update.posterior;
        if let Reading::Observed { value, .. } = reading {
            let [negative, positive] = update.predictive;
            let error = if value { negative } else { positive };
            let square = error * error;
            if error > 0. && square < f64::MIN_POSITIVE {
                return Err(Error::PrecisionLoss);
            }
            self.loss += square;
        }
        Ok(())
    }

    fn score(&self, count: u32) -> Score {
        match self.refuted {
            Some(tick) => Score::Refuted { tick },
            None => Score::MeanBrier(self.loss / f64::from(count)),
        }
    }
}

fn occurrence<'a>(
    start: &'a Explanation<'_>,
    previous: VariableId,
    sample: Sample,
    tick: i64,
) -> Result<Explanation<'a>, Error> {
    let [_, h, y] = start.variables();
    let state = h.at(tick);
    let sensor = y.at(tick);
    let ids = [previous, state, sensor];
    if sample.sensor != sensor ||
        matches!(sample.reading,Reading::Observed{recorded,..} if recorded!=tick) ||
        !ids.iter().all(|id| {
            start
                .graph()
                .variable(*id)
                .is_some_and(|v| v.domain() == Domain::Binary)
        })
    {
        return Err(Error::InvalidDesign);
    }
    let omitted_parent = start
        .graph()
        .edges()
        .iter()
        .filter_map(|edge| edge.direction())
        .any(|(parent, child)| {
            (child == state && parent != previous) ||
                (child == sensor && parent != state)
        });
    if omitted_parent {
        return Err(Error::InvalidDesign);
    }
    explain(start.graph(), ids, Mechanism::Dynamic, start.evidence())
}

/// Replay three fixed models on one admitted block of at most 128 ticks.
/// Each branch conditions only on its own past. A gap advances the state
/// without contributing loss. The host resolves the frozen plan, authorized
/// training split, prior and coherent unit assignment before this call.
/// No branch is selected or promoted to an intervention.
///
/// # Errors
/// Rejects invalid plans, unsupported trajectories, unknown or reordered
/// occurrences, late measurements, missing confirmation and precision loss.
/// Even after every model is refuted, remaining slots must be valid.
pub fn compare_regimes(
    start: &Explanation<'_>,
    plan: RegimePlan,
    samples: &[Sample],
) -> Result<Comparison, Error> {
    let evidence = start.evidence();
    let [mut previous, initial, sensor] = start.variables();
    if start.mechanism() != Mechanism::Dynamic ||
        evidence.alternative != Alternative::SensorDrift ||
        !matches!(evidence.search, Search::Proposed(_)) ||
        samples.len() > 128 ||
        initial.tick() != sensor.tick() ||
        previous.tick().and_then(|t| t.checked_add(1)) != initial.tick()
    {
        return Err(Error::InvalidDesign);
    }
    let mut stationary = Forecast::new(plan.baseline);
    let mut transition = Forecast::new(BinaryStep {
        transition: plan.changed_transition,
        ..plan.baseline
    });
    let mut sensor_drift = Forecast::new(BinaryStep {
        emission: plan.changed_emission,
        ..plan.baseline
    });
    let mut observed = 0_u32;
    for &sample in samples {
        let tick = previous
            .tick()
            .and_then(|t| t.checked_add(1))
            .ok_or(Error::InvalidDesign)?;
        let step = occurrence(start, previous, sample, tick)?;
        for model in [&mut stationary, &mut transition, &mut sensor_drift] {
            model.advance(&step, sample.reading, tick)?;
        }
        if matches!(sample.reading, Reading::Observed { .. }) {
            observed += 1;
        }
        previous = initial.at(tick);
    }
    if observed == 0 {
        return Err(Error::InvalidDesign);
    }
    Ok(Comparison {
        evidence,
        start: start.variables(),
        plan,
        observed,
        stationary: stationary.score(observed),
        transition_change: transition.score(observed),
        sensor_change: sensor_drift.score(observed),
    })
}
