//! Isolated GOL model and scoped instance checks for ESKG.
//!
//! The host authenticates the complete manifest and all rights. A checked
//! value is neither a commit receipt nor an authorization to disclose it.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod admission;
pub mod maintenance;
mod model;
#[cfg(test)]
mod tests;

pub use admission::{Checked, Host, Manifest, Target};
pub use model::{CANONICAL_SOURCE, Model};
