//! Candidate discovery on a privately admitted study.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[cfg(test)]
mod tests;

mod contract;
mod orientation;
mod search;
mod subsets;

pub use contract::*;
pub use search::PcStable;
