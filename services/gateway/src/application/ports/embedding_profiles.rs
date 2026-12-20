//! Resolve current tenant approval independently of inference and storage.

use anyhow::Result;
pub use galadril_registry::domain::embedding::EmbeddingProfile;

/// The two encoder pairs can be bound independently in the same tenant.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum EmbeddingUse {
    /// Passage search and temporary graphs over labels.
    Document,
    /// Search over durable entity observations.
    Entity,
}

/// Every list is a point-in-time decision. An index row conveys no approval.
#[async_trait::async_trait]
pub trait EmbeddingProfiles: Send + Sync {
    /// Loads the active, integrity-checked profiles for this tenant.
    async fn profiles(
        &self,
        tenant: &str,
        role: EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>>;
}
