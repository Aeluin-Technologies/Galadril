//! Private paired calibration on immutable, previously admitted inputs.
use std::time::{Duration, Instant};

use eskg_core::{Error, Key};
use galadril_ontology::rules::Program;

use super::{Cut, Delta, State, Strategy};

/// Execution order for a matched pair on the same worker.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Order {
    /// Time the revision first.
    ReviseFirst,
    /// Time full evaluation first.
    RebuildFirst,
}

/// Durations for equivalent complete transitions, before durable publication.
pub struct Sample {
    /// Checked revision including generation framing and both indexes.
    pub revision: Duration,
    /// Checked full component evaluation with the same delta calculation.
    pub rebuild: Duration,
}

#[derive(Eq, PartialEq)]
struct Shape {
    tenant: Key,
    domain: Key,
    tenant_pin: [u8; 32],
    collection: [u8; 32],
    archive: [u8; 32],
    program: [u8; 32],
    claims: (usize, usize),
    retained: usize,
    proofs: (usize, usize),
    enabled: usize,
    controls: ([u8; 32], [u8; 32]),
}

impl Shape {
    fn of(state: &State, cut: &Cut) -> Self {
        let old = &state.cut;
        let retained = old
            .claims
            .iter()
            .filter(|(k, a)| cut.claims.get(*k) == Some(*a))
            .count();
        Self {
            tenant: old.tenant.clone(),
            domain: old.domain.clone(),
            tenant_pin: old.tenant_pin,
            collection: *old.pin.collection(),
            archive: *old.pin.archive(),
            program: *state.model.scope().program(),
            claims: (old.claims.len(), cut.claims.len()),
            retained,
            proofs: (old.proofs.len(), cut.proofs.len()),
            enabled: state.model.supports().len(),
            controls: (*old.pin.inputs(), *cut.pin.inputs()),
        }
    }
}

/// A host-owned, disposable performance hint for one private workload.
/// Scope its lifetime to one worker configuration, audience and policy
/// epoch. Discard it on revocation. Never publish timing, sample counts or
/// path choice. Comparable cardinalities do not guarantee comparable costs.
pub struct Calibration {
    environment: Key,
    shape: Shape,
    revision_first: u32,
    rebuild_first: u32,
    unanimous: bool,
}

impl Calibration {
    /// Start without a preference. Inputs require prior host authorization.
    /// The host binds the environment key to worker, audience and policy
    /// epoch.
    ///
    /// # Errors
    /// Refuses a mismatched scope, discontinuity or immutable proof rewrite.
    pub fn new(
        state: &State,
        cut: &Cut,
        environment: &Key,
    ) -> Result<Self, Error> {
        state.validate_successor(cut)?;
        Ok(Self {
            environment: environment.clone(),
            shape: Shape::of(state, cut),
            revision_first: 0,
            rebuild_first: 0,
            unanimous: true,
        })
    }

    pub(super) fn prefers_rebuild(
        &self,
        state: &State,
        cut: &Cut,
        environment: &Key,
    ) -> bool {
        &self.environment == environment &&
            self.unanimous &&
            self.revision_first >= 3 &&
            self.revision_first == self.rebuild_first &&
            self.shape == Shape::of(state, cut)
    }

    pub(super) fn observe(
        &mut self,
        order: Order,
        revision: Duration,
        rebuild: Duration,
    ) -> Result<(), Error> {
        if revision.is_zero() || rebuild.is_zero() {
            return Err(Error::Unavailable);
        }
        let count = match order {
            Order::ReviseFirst => &mut self.revision_first,
            Order::RebuildFirst => &mut self.rebuild_first,
        };
        *count = count.checked_add(1).ok_or(Error::Budget)?;
        self.unanimous &= rebuild < revision;
        Ok(())
    }

    /// Run one offline comparison. Clone each input outside the timed region.
    /// Record a pair only after both paths agree exactly. Keep the samples
    /// and charge the full calibration cost separately from serving cost.
    ///
    /// # Errors
    /// Rejects different workload shapes, definition changes, invalid
    /// transitions, timer failures or any discrepancy. Discard the entire
    /// calibration and investigate a disagreement before serving this cut.
    pub fn measure(
        &mut self,
        state: &State,
        program: &Program,
        cut: &Cut,
        order: Order,
        environment: &Key,
    ) -> Result<Sample, Error> {
        state.validate_successor(cut)?;
        if &self.environment != environment ||
            self.shape != Shape::of(state, cut)
        {
            return Err(Error::Scope);
        }
        let trial = |rebuild| -> Result<(Delta, Duration), Error> {
            let input = cut.clone();
            let start = Instant::now();
            let delta = state.transition(program, input, rebuild)?;
            let duration = Instant::now()
                .checked_duration_since(start)
                .ok_or(Error::Unavailable)?;
            Ok((delta, duration))
        };
        let first = order == Order::RebuildFirst;
        let a = trial(first)?;
        let b = trial(!first)?;
        let ((revision, rev), (full, cold)) =
            if first { (b, a) } else { (a, b) };
        if revision.strategy != Strategy::Revise ||
            full.strategy != Strategy::MeasuredRebuild ||
            revision.obligations_changed != full.obligations_changed ||
            revision.removed != full.removed ||
            revision.inserted != full.inserted ||
            revision.invalidated != full.invalidated ||
            revision.refreshed != full.refreshed ||
            revision.next.output() != full.next.output() ||
            revision.next.manifest() != full.next.manifest() ||
            revision.next.certificate() != full.next.certificate() ||
            revision.next.postings() != full.next.postings()
        {
            self.unanimous = false;
            return Err(Error::Conflict);
        }
        self.observe(order, rev, cold)?;
        Ok(Sample {
            revision: rev,
            rebuild: cold,
        })
    }
}
