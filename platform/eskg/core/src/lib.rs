//! ESKG scoped revision and incidence contracts. Values never convey authority.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod domain;

pub use application::ports::*;
pub use domain::{identity::*, incidence::*, time::*};

#[cfg(test)]
mod tests;
pub use application::snapshot::*;
pub use domain::revision::*;
