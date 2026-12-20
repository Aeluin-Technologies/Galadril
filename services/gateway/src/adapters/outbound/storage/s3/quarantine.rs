//! Collect stale transfers even after the owning reservation has been deleted.
//! Every issued PUT expires in at most fifteen minutes and both reservation
//! types close within one hour. Repeated passes catch uploads that began
//! before cancellation but only became visible long after expiry.

use anyhow::{Context, Result, ensure};

use super::S3Uploader;

/// In-memory pagination only. Restarting at the first page is idempotent.
#[derive(Default)]
pub(crate) struct SweepCursor {
    key: Option<String>,
    version: Option<String>,
}

fn owned(key: &str) -> bool {
    let mut parts = key.split('/');
    for _ in 0..3 {
        if !parts.next().is_some_and(|s| !matches!(s, "" | "." | "..")) {
            return false;
        }
    }
    parts.next().is_some_and(|nonce| {
        nonce.len() == 32 && nonce.bytes().all(|b| b.is_ascii_hexdigit())
    }) && parts.next().is_none()
}

impl S3Uploader {
    /// Sweep at most one bounded page of the dedicated quarantine bucket.
    /// Use the listed version or ETag so an unversioned replacement cannot
    /// be deleted based on the timestamp of an older object.
    ///
    /// # Errors
    ///
    /// Listing errors restart the cursor. Failed individual deletes are
    /// retried on the next pass without starving the rest of the bucket.
    pub(crate) async fn sweep_staging(
        &self,
        cursor: &mut SweepCursor,
        now: i64,
    ) -> Result<()> {
        ensure!(
            self.staging_bucket != self.destination_bucket,
            "Staging requires a dedicated bucket"
        );
        let page = self
            .client
            .list_object_versions()
            .bucket(&self.staging_bucket)
            .max_keys(128)
            .set_key_marker(cursor.key.take())
            .set_version_id_marker(cursor.version.take())
            .send()
            .await
            .context("Quarantine inventory unavailable")?;
        if page.is_truncated() == Some(true) {
            cursor.key = Some(
                page.next_key_marker()
                    .context("Incomplete staging cursor")?
                    .to_owned(),
            );
            cursor.version = page.next_version_id_marker().map(str::to_owned);
        }
        let versions = page
            .versions()
            .iter()
            .map(|v| (v.key(), v.version_id(), v.last_modified(), v.e_tag()));
        let markers = page
            .delete_markers()
            .iter()
            .filter(|v| v.version_id().is_some())
            .map(|v| (v.key(), v.version_id(), v.last_modified(), None));
        let mut failed = false;
        for (key, version, modified, etag) in versions.chain(markers) {
            let (Some(key), Some(modified)) = (key, modified) else {
                continue;
            };
            if !owned(key) ||
                now.saturating_sub(modified.secs()) < 5400 ||
                (version.is_none() && etag.is_none())
            {
                continue;
            }
            if self
                .client
                .delete_object()
                .bucket(&self.staging_bucket)
                .key(key)
                .set_version_id(version.map(str::to_owned))
                .set_if_match(etag.map(str::to_owned))
                .send()
                .await
                .is_err()
            {
                failed = true;
            }
        }
        ensure!(!failed, "Staging deletion deferred");
        Ok(())
    }
}
