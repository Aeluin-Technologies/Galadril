//! Resolve current tenant approval independently of inference and storage.

use anyhow::Result;
pub use galadril_registry::domain::embedding::EmbeddingProfile;

/// Every list is a point-in-time decision. An index row conveys no approval.
#[async_trait::async_trait]
pub trait EmbeddingProfiles: Send + Sync {
    /// Loads the active, integrity-checked profiles for this tenant.
    async fn profiles(&self, tenant: &str) -> Result<Vec<EmbeddingProfile>>;
}
