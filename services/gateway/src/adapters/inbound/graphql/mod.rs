//! GraphQL inbound adapter.

mod acquisition;
mod administration;
pub mod auth;
mod capabilities;
pub mod context;
mod extension_ui;
mod gol;
pub mod ingestion;
mod instances;
pub(crate) mod models;
mod pengolo;
pub(crate) mod permit;
mod plugin_archive;
mod plugin_vault;
pub mod schema;
pub mod server;
pub(crate) mod sources;
