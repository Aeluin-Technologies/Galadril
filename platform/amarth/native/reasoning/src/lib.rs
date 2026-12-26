//! Challenges to frozen predictions under an already admitted study.
//!
//! The caller owns split provenance, matching, live authorization and release.
//! No scoring labels, identification claims, effect executor or shared state.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod diagnostics;
mod follow_up;
mod gain;
mod ranking;
mod review;
mod study;
#[cfg(test)]
mod tests;

pub use diagnostics::{Comparison, Residuals, SignTest, Status, sensitivity};
pub use follow_up::{
    FollowUp, Next, review_discovery, review_explanation, review_inference,
};
pub use gain::Gain;
pub use ranking::{StateEvidence, rank_states};
pub use review::{Alternative, Explanation, Measurement, Review};
pub use study::{Block, Design, Model, Report, Support, challenge};

/// Payload-free refusal before releasing an analysis.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    /// A quantity is outside its domain or overflowed.
    InvalidValue,
    /// Scope, study, graph, model or evidence cut disagree.
    Binding,
    /// An independent unit, model or measurement is duplicated.
    Duplicate,
    /// A fixed dimension or work limit is violated.
    Budget,
    /// The design does not support a paired comparison.
    Design,
    /// Admission was withdrawn during private computation.
    Cancelled,
}

impl std::fmt::Display for Error {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "{self:?}")
    }
}
impl std::error::Error for Error {}
