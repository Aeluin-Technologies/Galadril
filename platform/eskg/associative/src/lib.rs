//! Deterministic native associative retrieval over admitted occurrences.
//!
//! The trusted host supplies one complete, time-selected projection including
//! authorized links, model inputs and control pins. This kernel has no global
//! index or effect authority. All outputs are private staging values requiring
//! a fresh common authorization fence before use outside this computation.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod domain;
mod kernel;

pub use application::recall::*;
pub use domain::{
    channels::{Channel, Hit, Signal},
    incidence::{Link, Relation},
    index::{Index, Segment},
    walk::{Contribution, Mass, Profile, Status},
};

#[cfg(test)]
mod tests;
