//! Conditional writes and disclosures must commit with their audit record.

use anyhow::Result;
use galadril_registry::domain::frontend::VaultPurpose;

use crate::domain::plugin_vault::Handle;

/// Tenant is explicit to install RLS. The digest includes the owner and
/// remaining scope, never a value digest.
pub(crate) struct Address<'a> {
    pub tenant: &'a str,
    pub digest: &'a str,
}

/// Encrypted bytes only. No storage adapter receives plaintext or a key.
pub(crate) struct Sealed {
    pub key_id: String,
    pub envelope: Vec<u8>,
    pub expires_at: i64,
}

/// Revoke discards ciphertext immediately but preserves a CAS tombstone.
pub(crate) enum Change {
    Insert(Sealed),
    Replace(Sealed),
    Disclose,
    /// Reject a replay atomically via the audit event primary key.
    UseCredential(uuid::Uuid),
    Revoke,
    Delete,
}

pub(crate) struct Commit {
    pub handle: Handle,
    pub purpose: VaultPurpose,
    pub change: Change,
}

#[async_trait::async_trait]
pub(crate) trait VaultStore: Send + Sync {
    /// Recovers only the opaque current handle, auditing before release.
    async fn recover(&self, address: &Address<'_>) -> Result<Handle>;

    /// Reads an unexpired exact revision for authentication inside the host.
    async fn read(
        &self,
        address: &Address<'_>,
        handle: Handle,
    ) -> Result<Sealed>;

    /// Checks the live predecessor under lock and audits in the same commit.
    async fn commit(
        &self,
        address: &Address<'_>,
        effect: Commit,
    ) -> Result<()>;

    /// Reclaims a bounded batch of expired ciphertext.
    async fn cleanup(&self) -> Result<()>;
}
