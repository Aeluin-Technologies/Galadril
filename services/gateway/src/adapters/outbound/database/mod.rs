//! Database adapter.

pub mod audit;
pub mod bootstrap;
pub mod causal;
pub mod connection;
pub mod conversations;
pub mod document_index;
pub mod entity_states;
pub mod federation;
pub(crate) mod gol_native_settlements;
pub mod iam;
pub mod pengolo;
pub(crate) mod plugin_vault;
pub mod relations_age;
pub mod search;
pub mod sso;
pub mod user_directory;
