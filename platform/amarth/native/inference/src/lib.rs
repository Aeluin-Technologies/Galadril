//! Finite inference over admitted Amarth studies. Outputs remain private until
//! a host checks transitive obligations and orders release with revocations.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod bounds;
mod randomized;

pub use bounds::bounds;
pub use randomized::{Assignment, Contrast, Stratum, randomized};
