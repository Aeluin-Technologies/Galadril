//! Rust Intake oracle and broker transport.
#![deny(unsafe_code, missing_docs)]

pub mod adapters;
pub mod application;

pub use galadril_ingestion_bronze::{config, domain, telemetry};
