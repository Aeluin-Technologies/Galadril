//! Outbound adapter.

#![forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]

pub mod access;
pub mod database;
pub mod document_compiler;
pub mod embedding;
pub mod federation_membership;
pub mod polis;
pub mod registry;
mod registry_capability_activation;
mod registry_executables;
pub(crate) mod registry_mcp;
pub mod scribe;
pub mod storage;
pub mod utils;
