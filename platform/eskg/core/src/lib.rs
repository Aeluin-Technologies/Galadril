//! ESKG scoped revision and incidence contracts. Values never convey
//! authority.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod domain;

#[cfg(test)]
mod tests;

pub use application::bind::*;
pub use application::ports::*;
pub use application::release::*;
pub use application::snapshot::*;
pub use domain::assertion::*;
pub use domain::identity::*;
pub use domain::incidence::*;
pub use domain::journal::*;
pub use domain::provenance::*;
pub use domain::revision::*;
pub use domain::time::*;
