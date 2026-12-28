//! Conditional sensitivity over an authenticated LI population.
//!
//! The trusted composition root owns both the synchronous transfer fence
//! and the downstream computation grant. Neither a digest nor a saved result
//! gives a later reader permission. There is deliberately no resolver port.

use li_core::CommitVersion;
use li_core::scoped::Ref;
use li_storage::KvBackend;
use li_storage::ledger::population::handoff::Hypotheses;
use li_storage::ledger::population::{
    Authority, Exchange, Journal, Manifest, PROFILE,
};

/// Owner-supplied bitemporal selection and independently reviewed pins.
/// A frontier may select an older transaction for this particular event.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Cut<'a> {
    /// Independent commitment to the downstream question and register.
    pub protocol: [u8; 32],
    pub question: &'a Ref,
    pub valid_at: i64,
    pub known_at: CommitVersion,
    pub expected_revision: CommitVersion,
    pub expected_digest: [u8; 32],
}

/// A conditional point estimate or an explicit scientific obstruction.
/// Cancellation, invalid data and permission failures must abort instead.
#[derive(Clone, Copy)]
pub enum Outcome {
    Estimate(f64),
    NotIdentified,
}

/// Opaque refusal. Do not expose whether the selected revision exists.
#[derive(Debug)]
pub struct Unavailable;

/// Ordered outcomes under one immutable law. The source retains every
/// occurrence, score, chain, assumption, model and dependency, including
/// deferred observations. This profile never integrates empirical draws.
pub struct Sensitivity<'a> {
    selection: Cut<'a>,
    source: Hypotheses,
    outcomes: Vec<Outcome>,
}

impl Sensitivity<'_> {
    /// Exact question and two clocks used for this private computation.
    pub fn selection(&self) -> Cut<'_> {
        self.selection
    }

    /// The entire original scientific record, without an identity decision.
    pub fn source(&self) -> &Hypotheses {
        &self.source
    }

    /// Labels are local to the accompanying draw. Retain all repetitions
    /// and the original denominator even if identification fails.
    pub fn branches(
        &self,
    ) -> impl ExactSizeIterator<Item = (&[usize], f64, Outcome)> {
        self.source
            .draws()
            .zip(self.outcomes.iter().copied())
            .map(|((world, mass), outcome)| (world, mass, outcome))
    }

    /// Return missing draws over the original number of retained draws.
    pub fn missing(&self) -> (usize, usize) {
        let missing = self
            .outcomes
            .iter()
            .filter(|o| matches!(o, Outcome::NotIdentified))
            .count();
        (missing, self.outcomes.len())
    }
}

/// Evaluate each joint draw, in order, within the journal transfer grant.
///
/// The trusted reader must independently authenticate the selection,
/// downstream protocol, descriptor,
/// contract, roots and restricted GOL Read and Release before returning the
/// complete LI object. The owner pins the conditional protocol and its
/// inputs separately. The in-process evaluator may send only the authorized
/// projection to that provider. It must not publish partial effects.
///
/// # Errors
/// Any missing grant, substitution, execution error or cancellation
/// discards the whole result. Only a scientific obstruction may retain
/// a branch without an estimate. Historical reuse requires fresh authority.
pub fn condition<'a, B: KvBackend, A: Authority>(
    journal: &Journal<B, A>,
    selection: Cut<'a>,
    read: impl FnOnce(Cut<'_>, Exchange<'_>) -> Result<Hypotheses, Unavailable>,
    mut evaluate: impl FnMut(&Manifest, &[usize]) -> Result<Outcome, Unavailable>,
) -> Result<Sensitivity<'a>, Unavailable> {
    let transfer = |view: Exchange<'_>| {
        if selection.protocol == [0; 32] ||
            view.profile != PROFILE ||
            view.revision != selection.expected_revision ||
            view.digest != selection.expected_digest
        {
            return Err(Unavailable);
        }
        let source = read(selection, view)?;
        let proposal = source.proposal();
        if source.revision() != view.revision ||
            proposal.digest().map_err(|_| Unavailable)? != view.digest
        {
            return Err(Unavailable);
        }

        let mut outcomes = Vec::with_capacity(source.draws().len());
        for (world, _) in source.draws() {
            let outcome = evaluate(&proposal.manifest, world)?;
            if matches!(outcome, Outcome::Estimate(value) if !value.is_finite())
            {
                return Err(Unavailable);
            }
            outcomes.push(outcome);
        }
        Ok(Sensitivity {
            selection,
            source,
            outcomes,
        })
    };
    journal
        .export(
            selection.question,
            selection.valid_at,
            selection.known_at,
            transfer,
        )
        .map_err(|_| Unavailable)?
        .ok_or(Unavailable)?
}
