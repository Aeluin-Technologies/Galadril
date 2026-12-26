//! ESKG incremental maintenance.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod domain;
#[cfg(test)]
mod tests;
pub use domain::{
    influence::{Dependencies, INDEX_LIMIT},
    subscriptions::{SCAN_LIMIT, Subscription},
};
mod application;
pub use application::maintain::{Owner, Projection, Work};
pub use domain::frontier::{Cut, Plan};
