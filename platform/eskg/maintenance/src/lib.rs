//! Incremental maintenance over two complete, admitted ESKG projections.
//!
//! The trusted host supplies immutable snapshots, scoped dependencies and
//! live admission through [Owner]. [Projection] computes a sealed D1 delta,
//! updates selector cardinalities and schedules affected computations across
//! both dependency graphs. It rebuilds the projection for a reached causal
//! or probabilistic dependency with no smaller certified decomposition.
//! Owners execute and verify scientific semantics, including GOL proofs.
//!
//! All results are private. The host owns admission before preparing the
//! inputs, durable recovery, journal reconciliation and fenced disclosure.
//! A denied generation must be discarded before any narrower computation.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod domain;

pub use application::maintain::{InputChange, Owner, Projection, Work};
pub use application::supports::SupportGroups;
pub use domain::frontier::{Cut, Plan};
pub use domain::influence::{Dependencies, INDEX_LIMIT};
pub use domain::subscriptions::{SCAN_LIMIT, Subscription};

#[cfg(test)]
mod tests;
