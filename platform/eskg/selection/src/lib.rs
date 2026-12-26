//! Strict integer ranking adapter for a single privately admitted operation.
//!
//! The trusted owner authenticates the complete typed roster, including each
//! GOL identity to ESKG address binding, before invoking this calculation.
//! A projected snapshot never doubles as an admission decision. No payload,
//! receipt or result from this crate grants live authority to release data.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod budget;
mod projection;
mod ranking;

pub use projection::Input;
pub use ranking::{Selection, select};

/// Exact compact profile. An unknown profile requires a separate adapter.
pub const PROFILE: &str = "eskg-native-int-v1";

#[cfg(test)]
mod tests;
