//! Private durable publication boundary. No plugin receives an object locator.

use anyhow::Result;
use galadril_ontology::archive::ArchivePin;
use galadril_ontology::archive::instances::{ArchiveScope, InstanceArchive};
use galadril_ontology::instance::Instance;
use uuid::Uuid;

use super::instances::InstanceScope;

impl From<&InstanceScope> for ArchiveScope {
    fn from(scope: &InstanceScope) -> Self {
        Self {
            tenant: scope.tenant_id.clone(),
            owner_id: scope.owner_id.clone(),
            workspace: scope.workspace_id.clone(),
            capability_id: scope.capability_id.clone(),
            installation: scope.installation_id.clone(),
        }
    }
}

/// The outbox assigns a fresh object identity even on recreation.
/// A lease fences workers that resume after their deadline.
pub(crate) struct Claim {
    pub scope: InstanceScope,
    pub object: Uuid,
    pub lease: Uuid,
    pub work: ArchiveWork,
}

/// Cleanup can proceed without reading any historical field.
pub(crate) enum ArchiveWork {
    Publish(Box<Instance>),
    Remove,
}

/// A lease may settle only the operation it claimed.
pub(crate) enum Outcome {
    Verified(ArchivePin),
    Removed,
}

/// Publication starts after the authoritative transaction commits.
#[async_trait::async_trait]
pub(crate) trait ArchiveQueue: Send + Sync {
    /// Returns only tenants with eligible work, in deadline order.
    async fn tenants(&self) -> Result<Vec<String>>;

    /// Leases one immutable revision or deletion. Expiry permits replay.
    async fn claim(&self, tenant: &str) -> Result<Option<Claim>>;

    /// Atomically checks the lease and records verification or removal.
    async fn finish(&self, claim: &Claim, outcome: Outcome) -> Result<()>;
}

/// Only trusted, queue-selected object IDs enter the storage adapter.
#[async_trait::async_trait]
pub(crate) trait ArchiveObjects: Send + Sync {
    /// A replay must verify all bytes of the previous upload.
    async fn publish(
        &self,
        object: Uuid,
        archive: &InstanceArchive,
    ) -> Result<()>;

    /// Deletion of a retired, already absent object succeeds.
    async fn remove(&self, object: Uuid) -> Result<()>;
}
