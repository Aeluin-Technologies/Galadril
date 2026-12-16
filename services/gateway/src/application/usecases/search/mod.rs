//! Cross-domain search use cases.
//!
//! Security model:
//! - DB queries are tenant_id constrained.
//! - Entity evidence is visible only when both its identity and originating
//!   event are authorized through SpiceDB/Loth.

mod embeddings;
mod partition;
mod service;

pub use service::{
    EmbeddingSearch, GlobalSearchHit, SearchService, StructuredSearchQuery,
};
