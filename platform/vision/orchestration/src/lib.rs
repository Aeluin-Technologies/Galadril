//! Runtime-independent orchestration of scientific workers.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

pub use adapters::local::pool;
pub use adapters::ray::owner as ray;
pub use adapters::wire;
use adapters::{process, session};
pub use application::worker_runtime as runtime;
pub use domain::{inference, model, supervisor};

mod adapters;
mod application;
mod domain;
pub use adapters::deployment;
