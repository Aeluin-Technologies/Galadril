//! Rust application service and the shared Bronze primitives it consumes.

mod service;

pub use galadril_ingestion_bronze::application::{
    Evidence, FrameEncoder, layers, parser, pipeline, prepare_batch, router,
};
pub use service::IngestionService;
