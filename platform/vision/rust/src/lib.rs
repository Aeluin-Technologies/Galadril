//! Galadril's orchestration authority for immutable publications and
//! executions.
//!
//! Domain values and rules live under `domain/`. Application services own
//! their ports, and adapters translate the Registry, Gateway, Kafka,
//! PostgreSQL and runtime contracts. The binary assembles the workload.
//! Publication owns immutable tenant and revision coordinates. Execution
//! owns the attempt and fenced completion, and never grants another writer
//! authority merely because the caller stopped waiting. The GOL authority
//! owns transfer permits and signed replay evidence. Broker delivery and
//! ledger completion are separate effects linked by stable command IDs.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

pub use adapters::clock;
pub use adapters::gateway::authorization as gateway;
pub use adapters::kafka::{ingress as ingress_kafka, worker as kafka};
use adapters::postgres::identity_ownership;
pub use adapters::postgres::study::{StudyExecution, StudyTransaction};
pub use adapters::postgres::{
    ledger as ledger_postgres, ray_journal as runtime_journal,
};
pub use adapters::registry::publications as publication_registry;
pub use adapters::schedule::proof_file as schedule_proofs;
pub use application::gol::service as gol;
pub use application::ingress::{
    dispatch as command_dispatch, observation as ingress_observation,
    service as ingress,
};
pub use application::schedule::service as schedule;
pub use application::worker::service as worker_service;
pub use application::{
    authorization, execution_repository, execution_state as ledger, ports,
    publication_repository,
};
use application::{execution_fingerprint, result_codec};
pub use domain::command::admission;
use domain::command::input as command_input;
use domain::execution_output;
pub use domain::{execution_policy, publication};

mod adapters;
mod application;
mod domain;

pub use domain::artifact::ArtifactDigest;
pub use domain::command::evidence::{
    InvalidEvidence, ResultCheckpoint, StagingAdmission,
};
