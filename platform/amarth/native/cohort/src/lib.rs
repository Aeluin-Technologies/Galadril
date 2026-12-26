//! Static Amarth cohort assembly from a complete, admitted study frame.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[cfg(test)]
mod tests;

mod binary;
mod manifest;
mod stage;

pub use binary::{
    Assessment, BINARY_PROFILE, BinaryStudy, CompleteDesign, Disposition,
    estimate,
};
use knowledge_contracts::{Owner, Refused, Site, calculate};
pub use manifest::{CohortSite, Column, Frame, ROLES, Recorded, StudyPlan};
use stage::stage;
pub use stage::{Outcome, Row, StagedCohort};

/// Uniform private refusal of incompatible, incomplete or oversized frames.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct InvalidFrame;
impl std::fmt::Display for InvalidFrame {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str("incompatible study frame")
    }
}
impl std::error::Error for InvalidFrame {}

/// Consume one trusted owner attempt and return a private cohort only
/// after all controls and contributors pass the final handoff fence.
/// The independently resolved plan must cover every mandatory study unit.
/// The trusted host owns authentication, scope interning, cumulative
/// resources, cancellation, revocation ordering and the immutable journal.
///
/// # Errors
///
/// All failed decisions, study mismatches and fence refusals destroy the
/// staged result and return the same payload-free error.
pub fn assemble(
    owner: impl Owner<CohortSite>,
    plan: &StudyPlan,
    proposed: &[Site<CohortSite>],
) -> Result<StagedCohort, Refused> {
    calculate(owner, plan.context(), proposed, |batch| {
        stage(batch, plan, None).map_err(|_| Refused)
    })
}
