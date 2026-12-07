//! Runtime-independent orchestration of scientific workers.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[path = "domain/model.rs"]
pub mod model;

#[path = "application/local/pool.rs"]
pub mod pool;
#[path = "adapters/process.rs"]
mod process;
#[path = "application/ray/owner.rs"]
pub mod ray;
#[path = "adapters/session.rs"]
mod session;
#[path = "domain/supervisor.rs"]
pub mod supervisor;
#[path = "adapters/wire.rs"]
pub mod wire;

#[path = "application/worker_runtime.rs"]
pub mod runtime;
