//! Gateway domain.

#![forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]

pub mod agent_activity;

pub mod capabilities;
pub mod chatgpt;
pub mod directory_label;
pub(crate) mod discovery;
pub mod document_retrieval;
pub mod evidence;
pub mod federation;
pub(crate) mod instance_workspace;
pub mod mcp_workspace;
pub(crate) mod models;
pub mod navigation;
pub mod pengolo;
pub(crate) mod plugin_vault;
pub mod profiled_embedding;
pub mod redaction;
pub(crate) mod source_policy;
pub mod sso;
mod storage;
mod tenant;
pub mod upload;

pub use storage::*;
pub use tenant::validate_tenant_id;
