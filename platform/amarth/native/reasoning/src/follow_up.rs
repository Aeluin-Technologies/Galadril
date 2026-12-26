//! Private follow-up decisions that borrow their complete scientific source.

use amarth_discovery::{Discovery, Request};
use amarth_graph::{Revision, VariableId};
use amarth_inference::{Query, Verified};
use amarth_latent::{Discriminator, Evidence, Explanation, Mechanism, Search};

use crate::Error;

/// A next evidence need or a reason to abstain. No variant permits execution.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Next {
    /// Host must reserve a fresh independent cohort in a successor study.
    IndependentConfirmation,
    /// Recheck a proposed observational discriminator and its eligibility.
    Observe(Discriminator, Revision),
    /// An intervention would need separate feasibility and authority checks.
    DesignReview(Revision),
    /// No available measurement separates the rivals under the pinned search.
    Indistinguishable(Revision),
    /// Identification alone leaves sample support and estimation open.
    CheckSupport,
    /// Verified structural obstruction. No point claim or numerical fallback.
    Nonidentifiable,
}

/// An immutable, private decision paired with all upstream evidence.
/// The host resolves the expected pins independently and rechecks every
/// obligation, including negative evidence, before any handoff.
pub struct FollowUp<'a, T> {
    source: &'a T,
    next: Next,
}
impl<'a, T> FollowUp<'a, T> {
    /// Full original outcome, including unresolved marks and conflicts.
    pub fn source(&self) -> &'a T {
        self.source
    }

    /// Request or abstention, never a proof of causal validity.
    pub fn next(&self) -> Next {
        self.next
    }
}

/// Preserve the entire search output without selecting a graph completion.
/// The caller checks cohort independence and admits confirmation separately.
///
/// # Errors
/// Returns a binding error on a changed protocol, study, premise, ceiling,
/// output revision or variable universe.
pub fn review_discovery<'a>(
    expected: &Request,
    source: &'a Discovery,
) -> Result<FollowUp<'a, Discovery>, Error> {
    if expected.study != source.study() ||
        expected.protocol != source.protocol() ||
        expected.output != source.revision() ||
        expected.budget != source.budget() ||
        expected.premises != source.premises() ||
        expected.variables.len() != source.variables().len()
    {
        return Err(Error::Binding);
    }
    let mut variables = expected.variables.clone();
    variables.sort_unstable();
    if variables != source.variables() {
        return Err(Error::Binding);
    }
    Ok(FollowUp {
        source,
        next: Next::IndependentConfirmation,
    })
}

/// Retain the checked motif and its rival, refutation and search manifests.
/// A randomization proposal only reaches design review.
///
/// # Errors
/// Rejects changes in ordered roles, mechanism or any evidence binding.
pub fn review_explanation<'a, 'g>(
    source: &'a Explanation<'g>,
    roles: [VariableId; 3],
    mechanism: Mechanism,
    evidence: Evidence,
) -> Result<FollowUp<'a, Explanation<'g>>, Error> {
    if roles != source.variables() ||
        mechanism != source.mechanism() ||
        evidence != source.evidence()
    {
        return Err(Error::Binding);
    }
    let next = match (evidence.search, source.discriminator()) {
        (Search::Undistinguished(pin), None) => Next::Indistinguishable(pin),
        (Search::Proposed(pin), Some(Discriminator::Randomization)) => {
            Next::DesignReview(pin)
        },
        (Search::Proposed(pin), Some(test)) => Next::Observe(test, pin),
        _ => return Err(Error::Design),
    };
    Ok(FollowUp { source, next })
}

/// Route a replay-verified marginal result. Incomplete searches, unavailable
/// samples and numerical failures remain separate upstream failures.
///
/// # Errors
/// Rejects any mismatch with the independently supplied full target query.
pub fn review_inference<'a, 'p, 'g>(
    expected: &Query<'_>,
    source: &'a Verified<'p, 'g>,
) -> Result<FollowUp<'a, Verified<'p, 'g>>, Error> {
    let (query, next) = match source {
        Verified::Functional(f) => (f.query(), Next::CheckSupport),
        Verified::Obstruction(o) => (o.query(), Next::Nonidentifiable),
    };
    if query != expected {
        return Err(Error::Binding);
    }
    Ok(FollowUp { source, next })
}
