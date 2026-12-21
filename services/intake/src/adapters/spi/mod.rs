//! Rust broker transport and shared workload adapters.

pub mod kafka;

pub use galadril_ingestion_bronze::adapters::spi::{
    permits, pipelines, storage,
};
