//! Gateway application usecases.

pub mod audit;
pub mod authorization;
pub mod capabilities;
pub mod causal;
pub mod chat_tools;
pub mod control_plane;
pub mod conversations;
mod document_scheduling;
pub mod documents;
pub(crate) mod embedding;
pub mod evidence;
pub(crate) mod executable_capabilities;
pub mod explore;
pub(crate) mod extension_frontend;
pub mod general_access;
pub mod gol;
pub mod iam_admin;
pub mod identity;
pub(crate) mod instance_archives;
pub(crate) mod instances;
pub mod mcp_delegation;
pub mod pengolo;
pub mod pipelines;
mod relationship_retry;
pub mod search;
pub(crate) mod source_worker;
pub(crate) mod sources;
pub mod sso_admin;
pub mod uploads;

pub mod agent_interactions;
pub(crate) mod vault;
