//! S3 stores immutable artifacts; libSQL never stores templates or PDF bytes.
use anyhow::{Context, Result, ensure};
use aws_sdk_s3::Client;
use aws_sdk_s3::primitives::ByteStream;
use aws_sdk_s3::types::{Delete, ObjectIdentifier};
use galadril_document_compiler::domain::MAX_PDF_BYTES;
use sha2::{Digest, Sha256};

use crate::ports::ObjectStore;

const MAX_ARTIFACT_BYTES: usize = MAX_PDF_BYTES;
const MAX_VERSION_PAGE: u16 = 1_000;

pub struct S3Objects {
    client: Client,
    bucket: String,
}

struct ArtifactBody {
    stream: ByteStream,
    length: usize,
}

impl ArtifactBody {
    async fn read(mut self, mut consume: impl FnMut(&[u8])) -> Result<()> {
        let mut remaining = self.length;
        while let Some(chunk) = self.stream.try_next().await? {
            remaining = remaining
                .checked_sub(chunk.len())
                .context("Artifact exceeds declared length")?;
            consume(&chunk);
        }
        ensure!(remaining == 0, "Incomplete artifact body");
        Ok(())
    }
}

impl S3Objects {
    /// Verifies that storage responds to the configured bucket credentials.
    ///
    /// # Errors
    ///
    /// Propagates a rejected or unsuccessful bucket probe.
    pub async fn probe(&self) -> Result<()> {
        self.client
            .head_bucket()
            .bucket(&self.bucket)
            .send()
            .await?;
        Ok(())
    }

    /// Binds the object adapter to one deployment bucket.
    ///
    /// # Errors
    ///
    /// Rejects an empty bucket name or one longer than 63 bytes.
    pub fn new(client: Client, bucket: String) -> Result<Self> {
        ensure!(
            !bucket.is_empty() && bucket.len() <= 63,
            "Invalid artifact bucket"
        );
        Ok(Self { client, bucket })
    }

    async fn open_artifact(
        &self,
        key: &str,
        limit: usize,
    ) -> Result<ArtifactBody> {
        let object = self
            .client
            .get_object()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await?;
        let length = object
            .content_length()
            .and_then(|length| usize::try_from(length).ok())
            .filter(|length| *length <= limit.min(MAX_ARTIFACT_BYTES))
            .context("Artifact exceeds limit")?;
        Ok(ArtifactBody {
            stream: object.body,
            length,
        })
    }

    async fn delete_batch<'a>(
        &self,
        key: &str,
        ids: impl Iterator<Item = Option<&'a str>> + Send,
    ) -> Result<()> {
        let objects = ids
            .map(|id| {
                ObjectIdentifier::builder()
                    .key(key)
                    .version_id(id.filter(|id| !id.is_empty()).context(
                        "S3 omitted an artifact version identifier",
                    )?)
                    .build()
                    .context("Invalid artifact version identifier")
            })
            .collect::<Result<Vec<_>>>()?;
        if objects.is_empty() {
            return Ok(());
        }
        let delete = Delete::builder()
            .set_objects(Some(objects))
            .quiet(true)
            .build()
            .context("Invalid artifact version batch")?;
        let response = self
            .client
            .delete_objects()
            .bucket(&self.bucket)
            .delete(delete)
            .send()
            .await?;
        ensure!(
            response.errors().is_empty(),
            "Artifact version purge failed"
        );
        Ok(())
    }
}

#[async_trait::async_trait]
impl ObjectStore for S3Objects {
    async fn get(&self, key: &str, limit: usize) -> Result<Vec<u8>> {
        let body = self.open_artifact(key, limit).await?;
        let mut bytes = Vec::with_capacity(body.length);
        body.read(|chunk| bytes.extend_from_slice(chunk)).await?;
        Ok(bytes)
    }

    async fn exists(&self, key: &str) -> Result<bool> {
        match self
            .client
            .head_object()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await
        {
            Ok(_) => Ok(true),
            Err(error)
                if error
                    .as_service_error()
                    .is_some_and(|error| error.is_not_found()) =>
            {
                Ok(false)
            },
            Err(error) => Err(error.into()),
        }
    }

    /// Conditional writes preserve revisions across concurrent Gateway
    /// replicas.
    async fn put_new(&self, key: &str, data: Vec<u8>) -> Result<()> {
        ensure!(data.len() <= MAX_ARTIFACT_BYTES, "Artifact exceeds limit");
        let payload = ByteStream::from(data).into_inner();
        // The SDK clone shares the immutable in-memory bytes. The local body
        // remains available for an exact retry check after a failed write.
        let request = payload
            .try_clone()
            .context("Artifact body is not replayable")?;
        match self
            .client
            .put_object()
            .bucket(&self.bucket)
            .key(key)
            .if_none_match("*")
            .set_tagging(
                key.contains("/jobs/")
                    .then(|| "galadril-retention=seven-days".to_owned()),
            )
            .body(ByteStream::new(request))
            .send()
            .await
        {
            Ok(_) => Ok(()),
            Err(error)
                if error.raw_response().is_some_and(|response| {
                    response.status().as_u16() == 412
                }) =>
            {
                let bytes = payload
                    .bytes()
                    .context("Missing in-memory artifact body")?;
                let existing = self.open_artifact(key, bytes.len()).await?;
                ensure!(
                    existing.length == bytes.len(),
                    "Immutable artifact conflict"
                );
                let mut digest = Sha256::new();
                existing.read(|chunk| digest.update(chunk)).await?;
                ensure!(
                    digest.finalize() == Sha256::digest(bytes),
                    "Immutable artifact conflict"
                );
                Ok(())
            },
            Err(error) => Err(error.into()),
        }
    }

    async fn delete(&self, key: &str) -> Result<()> {
        self.client
            .delete_object()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await?;
        let versions = self
            .client
            .list_object_versions()
            .bucket(&self.bucket)
            .prefix(key)
            .max_keys(i32::from(MAX_VERSION_PAGE))
            .send()
            .await?;
        ensure!(
            versions.is_truncated() != Some(true) &&
                versions
                    .versions()
                    .len()
                    .saturating_add(versions.delete_markers().len()) <=
                    usize::from(MAX_VERSION_PAGE),
            "Artifact version limit exceeded"
        );
        // Keep the key hidden if any data version could not be removed.
        self.delete_batch(
            key,
            versions
                .versions()
                .iter()
                .filter(|version| version.key() == Some(key))
                .map(|version| version.version_id()),
        )
        .await?;
        // The pinned RustFS implementation can leave markers when a retry
        // sends multiple marker versions for the same key in one batch.
        for marker in versions
            .delete_markers()
            .iter()
            .filter(|marker| marker.key() == Some(key))
        {
            let version = marker
                .version_id()
                .filter(|id| !id.is_empty())
                .context("S3 omitted an artifact marker identifier")?;
            self.client
                .delete_object()
                .bucket(&self.bucket)
                .key(key)
                .version_id(version)
                .send()
                .await?;
        }
        Ok(())
    }

    async fn list(
        &self,
        prefix: &str,
        after: &str,
    ) -> Result<(Vec<String>, String)> {
        ensure!(
            after.is_empty() || after.starts_with(prefix),
            "Invalid catalog cursor"
        );
        let result = self
            .client
            .list_objects_v2()
            .bucket(&self.bucket)
            .prefix(prefix)
            .max_keys(50)
            .set_start_after((!after.is_empty()).then(|| after.to_owned()))
            .send()
            .await?;
        let keys: Vec<String> = result
            .contents()
            .iter()
            .filter_map(|object| object.key().map(str::to_owned))
            .collect();
        let cursor = if result.is_truncated() == Some(true) {
            keys.last().cloned().unwrap_or_default()
        } else {
            String::new()
        };
        Ok((keys, cursor))
    }
}
