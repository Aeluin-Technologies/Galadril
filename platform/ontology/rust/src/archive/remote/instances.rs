//! Private immutable derivatives of ledger revisions and snapshots.
//!
//! The trusted host first reserves a random UUID in its transactional
//! outbox, then supplies that same UUID on every retry. The ledger owns
//! the mapping, pin and publication decision. There is no S3 active pointer.

use aws_sdk_s3::Client;
use uuid::Uuid;

use super::s3::{Condition, S3};
use super::{RemoteError, RemoteOptions};
use crate::archive::instances::InstanceArchive;

/// The backend owns the client, bucket and object identities.
pub struct InstanceObjects(S3);

fn key(id: Uuid) -> String {
    format!("{}.golc", id.simple())
}

impl InstanceObjects {
    /// Reuses the definition store's unversioned conditional-write probe.
    ///
    /// # Errors
    ///
    /// Rejects missing or unsupported storage and unavailable probes.
    pub async fn connect(
        client: Client,
        bucket: &str,
    ) -> Result<Self, RemoteError> {
        if bucket.is_empty() {
            return Err(RemoteError::Configuration);
        }
        let storage = S3::new(
            client,
            bucket,
            "gol/instances/v1/".into(),
            RemoteOptions::default().timeout,
        );
        storage.ensure_unversioned().await?;
        storage.probe().await?;
        Ok(Self(storage))
    }

    /// Conditionally writes a single complete object and verifies every
    /// byte, including when a previous writer lost its acknowledgement.
    ///
    /// # Errors
    ///
    /// Rejects a conflicting upload, invalid readback, or transport failure.
    pub async fn publish(
        &self,
        id: Uuid,
        archive: &InstanceArchive,
    ) -> Result<(), RemoteError> {
        let key = key(id);
        let bytes = archive.bytes();
        let written =
            match self.0.put(&key, bytes.to_vec(), Condition::Create).await {
                Ok(etag) => Some(etag),
                Err(RemoteError::Conflict) => None,
                Err(error) => return Err(error),
            };
        let (stored, etag) = self
            .0
            .get(&key, bytes.len())
            .await?
            .ok_or(RemoteError::Missing)?;
        if written.is_some_and(|expected| expected != etag) || stored != bytes
        {
            return Err(RemoteError::Integrity);
        }
        Ok(())
    }

    /// Removes an object after the ledger has fenced writers and waited
    /// through the retirement interval. Repeating this operation is safe.
    ///
    /// # Errors
    ///
    /// Returns storage errors so the durable cleanup job can be retried.
    pub async fn remove(&self, id: Uuid) -> Result<(), RemoteError> {
        self.0.ensure_unversioned().await?;
        self.0.delete(&key(id)).await
    }
}
