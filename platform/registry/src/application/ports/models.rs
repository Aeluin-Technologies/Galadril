//! Artifact admission belongs to trusted Registry storage.

use anyhow::Result;
use async_trait::async_trait;

use crate::domain::models::LocalDeployment;

/// Install immutable assets before any binding can reference their snapshot.
#[async_trait]
pub trait ModelArtifacts: Send + Sync {
    /// Remove one tenant's installed snapshots and dedicated staging objects.
    ///
    /// # Errors
    /// Rejects competing admission, invalid scope or failed erasure.
    async fn purge(&self, tenant: &str) -> Result<()>;

    /// Resolve only the authenticated scope and the declared content address.
    /// No tenant-provided path, URL, deserializer or code is accepted.
    ///
    /// # Errors
    /// Fails for missing assets, unapproved storage, quota or integrity
    /// errors.
    async fn install(
        &self,
        tenant: Option<&str>,
        deployment: LocalDeployment<'_>,
    ) -> Result<()>;
}
