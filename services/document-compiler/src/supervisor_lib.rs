//! Test harness exercises production supervision without storage dependencies.

#![forbid(
    clippy::missing_errors_doc,
    clippy::missing_panics_doc,
    clippy::missing_safety_doc
)]

pub mod sandbox_policy;
pub mod supervisor;
