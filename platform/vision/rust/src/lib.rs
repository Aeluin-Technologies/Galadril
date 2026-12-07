//! Galadril's orchestration authority for immutable publications and
//! executions.
//!
//! Domain values and rules live under `domain/`. Application services own
//! their ports, and adapters translate the Registry, Gateway, Kafka,
//! PostgreSQL and runtime contracts. The binary assembles the workload.
//! Module names at the crate boundary are stable across the source layout.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[path = "domain/command/input.rs"]
mod command_input;
#[path = "adapters/postgres/identity_ownership.rs"]
mod identity_ownership;

#[path = "application/gol/service.rs"]
pub mod gol;
#[path = "application/execution_state.rs"]
pub mod ledger;
#[path = "adapters/postgres/ledger.rs"]
pub mod ledger_postgres;
#[path = "domain/publication.rs"]
pub mod publication;
#[path = "adapters/registry/publications.rs"]
pub mod publication_registry;

#[path = "domain/command/admission.rs"]
pub mod admission;
#[path = "application/ingress/dispatch.rs"]
pub mod command_dispatch;
#[path = "application/ingress/service.rs"]
pub mod ingress;
#[path = "adapters/kafka/ingress.rs"]
pub mod ingress_kafka;
#[path = "application/ingress/observation.rs"]
pub mod ingress_observation;
#[path = "adapters/kafka/worker.rs"]
pub mod kafka;
#[path = "adapters/postgres/ray_journal.rs"]
pub mod runtime_journal;
#[path = "application/schedule/service.rs"]
pub mod schedule;
#[path = "application/worker/service.rs"]
pub mod worker_service;

#[path = "application/ports.rs"]
pub mod ports;

#[path = "adapters/runtime/local.rs"]
mod local_runtime;

#[path = "application/execution_repository.rs"]
pub mod execution_repository;

#[path = "adapters/kafka/result_codec.rs"]
mod result_codec;

#[path = "application/publication_repository.rs"]
pub mod publication_repository;

#[path = "application/authorization.rs"]
pub mod authorization;

#[path = "application/execution_fingerprint.rs"]
mod execution_fingerprint;

#[path = "adapters/clock.rs"]
pub mod clock;

#[path = "domain/execution_output.rs"]
mod execution_output;

#[path = "domain/execution_policy.rs"]
pub mod execution_policy;
