//! Runtime-independent orchestration of scientific workers.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

pub mod pool;
mod process;
pub mod ray;
mod session;
pub mod supervisor;
pub mod wire;
