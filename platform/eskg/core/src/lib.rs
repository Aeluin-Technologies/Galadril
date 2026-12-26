//! ESKG scoped revision and incidence contracts. Values never convey authority.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod application;
mod domain;

#[cfg(test)]
mod tests;

pub use application::{bind::*, ports::*, snapshot::*};
pub use domain::{
    assertion::*, identity::*, incidence::*, revision::*, time::*,
};
