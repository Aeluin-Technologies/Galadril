//! Galadril publication, authorization and durability adapters for Vision.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod command_input;
mod identity_ownership;

pub mod gol;
pub mod ledger;
pub mod ledger_postgres;
pub mod publication;
pub mod publication_registry;

pub mod admission;
pub mod command_dispatch;
pub mod ingress;
pub mod ingress_kafka;
pub mod ingress_observation;
pub mod kafka;
pub mod runtime_journal;
pub mod schedule;
pub mod worker_service;
