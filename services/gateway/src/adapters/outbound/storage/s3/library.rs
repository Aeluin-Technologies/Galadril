use std::time::Duration;

use anyhow::{Context, Result};
use aws_sdk_s3::presigning::PresigningConfig;
use aws_sdk_s3::types::{MetadataDirective, TaggingDirective};

use super::S3Uploader;

#[async_trait::async_trait]
impl crate::application::ports::pengolo_store::PengoloObjects for S3Uploader {
    async fn write_staging(
        &self,
        file: &crate::application::ports::pengolo_store::StagedFile<'_>,
        data: axum::body::Bytes,
    ) -> Result<()> {
        Self::validate_staging_key(
            file.source,
            file.tenant,
            file.owner,
            "pengolo",
        )?;
        anyhow::ensure!(
            i64::try_from(data.len())? == file.size &&
                file.generated &&
                matches!(
                    file.mime,
                    "application/pdf" |
                        "application/zip" |
                        "text/plain" |
                        "image/png" |
                        "image/jpeg"
                ),
            "Invalid generated file"
        );
        match self
            .client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(file.source)
            .if_none_match("*")
            .content_type(file.mime)
            .content_length(file.size)
            .content_disposition(format!(
                "attachment; filename*=UTF-8''{}",
                urlencoding::encode(file.name)
            ))
            .checksum_sha256(file.checksum)
            .metadata("tenant", file.tenant)
            .metadata("owner", file.owner)
            .metadata("purpose", "pengolo")
            .metadata("filename", urlencoding::encode(file.name))
            .body(aws_sdk_s3::primitives::ByteStream::from(data))
            .send()
            .await
        {
            Ok(_) => Ok(()),
            Err(error)
                if error.raw_response().is_some_and(|response| {
                    response.status().as_u16() == 412
                }) =>
            {
                Ok(())
            },
            Err(_) => anyhow::bail!("Generated file staging unavailable"),
        }
    }

    async fn upload_url(
        &self,
        file: &crate::application::ports::pengolo_store::StagedFile<'_>,
    ) -> Result<(String, std::collections::BTreeMap<String, String>)> {
        Self::validate_staging_key(
            file.source,
            file.tenant,
            file.owner,
            "pengolo",
        )?;
        Self::validate_tenant_object_key(file.destination, file.tenant)?;
        let disposition = format!(
            "attachment; filename*=UTF-8''{}",
            urlencoding::encode(file.name)
        );
        let request = self
            .upload_client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(file.source)
            .if_none_match("*")
            .content_type(file.mime)
            .content_length(file.size)
            .content_disposition(disposition)
            .checksum_sha256(file.checksum)
            .metadata("tenant", file.tenant)
            .metadata("owner", file.owner)
            .metadata("purpose", "pengolo")
            .metadata("filename", urlencoding::encode(file.name))
            .presigned(PresigningConfig::expires_in(Duration::from_secs(300))?)
            .await
            .context("File upload unavailable")?;
        let headers = request
            .headers()
            .filter(|(key, _)| {
                key.starts_with("x-amz-") ||
                    matches!(
                        *key,
                        "content-type" |
                            "content-disposition" |
                            "if-none-match"
                    )
            })
            .map(|(key, value)| (key.to_owned(), value.to_owned()))
            .collect();
        Ok((request.uri().to_owned(), headers))
    }

    async fn finalize(
        &self,
        file: &crate::application::ports::pengolo_store::StagedFile<'_>,
    ) -> Result<i64> {
        use aws_sdk_s3::types::{ChecksumAlgorithm, ChecksumMode};
        Self::validate_staging_key(
            file.source,
            file.tenant,
            file.owner,
            "pengolo",
        )?;
        Self::validate_tenant_object_key(file.destination, file.tenant)?;
        let head = self
            .client
            .head_object()
            .bucket(&self.staging_bucket)
            .key(file.source)
            .checksum_mode(ChecksumMode::Enabled)
            .send()
            .await
            .context("Uploaded file unavailable")?;
        let metadata = head.metadata().context("Missing file metadata")?;
        anyhow::ensure!(
            head.content_type() == Some(file.mime) &&
                head.content_length() == Some(file.size) &&
                head.checksum_sha256() == Some(file.checksum) &&
                metadata.get("tenant").map(String::as_str) ==
                    Some(file.tenant) &&
                metadata.get("owner").map(String::as_str) ==
                    Some(file.owner) &&
                metadata.get("purpose").map(String::as_str) ==
                    Some("pengolo") &&
                metadata.get("filename").map(String::as_str) ==
                    Some(urlencoding::encode(file.name).as_ref()),
            "Uploaded file metadata mismatch"
        );
        let uploaded_at = head
            .last_modified()
            .context("Missing upload timestamp")?
            .to_millis()?;
        anyhow::ensure!(
            (0..crate::domain::pengolo::STAGING_TTL_MS).contains(
                &chrono::Utc::now()
                    .timestamp_millis()
                    .saturating_sub(uploaded_at)
            ),
            "Staging upload expired"
        );
        let etag = head.e_tag().context("Missing upload version")?;
        let prefix = self
            .client
            .get_object()
            .bucket(&self.staging_bucket)
            .key(file.source)
            .if_match(etag)
            .set_version_id(head.version_id().map(str::to_owned))
            .range("bytes=0-8191")
            .send()
            .await
            .context("File format verification unavailable")?;
        let prefix = prefix
            .body
            .collect()
            .await
            .context("File format verification unavailable")?
            .into_bytes();
        crate::domain::pengolo::validate_file_prefix(file.mime, &prefix)?;
        let content = self
            .client
            .get_object()
            .bucket(&self.staging_bucket)
            .key(file.source)
            .if_match(etag)
            .set_version_id(head.version_id().map(str::to_owned))
            .send()
            .await
            .context("Staged file unavailable")?;
        crate::adapters::outbound::inspection::inspect(
            self.controls.as_ref(),
            crate::application::ports::upload_inspection::InspectionScope {
                tenant: file.tenant,
                actor: file.owner,
                object: file.source,
            },
            file.mime,
            file.size,
            file.checksum,
            content.body,
        )
        .await?;
        let mut source = format!(
            "{}/{}",
            self.staging_bucket,
            urlencoding::encode(file.source)
        );
        if let Some(version) = head.version_id() {
            source.push_str("?versionId=");
            source.push_str(&urlencoding::encode(version));
        }
        let copied = self
            .client
            .copy_object()
            .bucket(&self.destination_bucket)
            .key(file.destination)
            .copy_source(source)
            .copy_source_if_match(etag)
            .if_none_match("*")
            .metadata_directive(MetadataDirective::Replace)
            .tagging_directive(TaggingDirective::Replace)
            .set_tagging(
                file.generated
                    .then(|| "galadril-retention=seven-days".into()),
            )
            .content_type(file.mime)
            .content_disposition(format!(
                "attachment; filename*=UTF-8''{}",
                urlencoding::encode(file.name)
            ))
            .checksum_algorithm(ChecksumAlgorithm::Sha256)
            .metadata("tenant", file.tenant)
            .metadata("owner", file.owner)
            .metadata("purpose", "pengolo")
            .metadata("filename", urlencoding::encode(file.name))
            .metadata("upload-sha256", file.checksum)
            .metadata("staging-source", file.source)
            .send()
            .await;
        if copied.is_err() {
            // A concurrent finalization may already have promoted this exact
            // immutable object.
            let existing = self
                .client
                .head_object()
                .bucket(&self.destination_bucket)
                .key(file.destination)
                .checksum_mode(ChecksumMode::Enabled)
                .send()
                .await
                .context("File promotion unavailable")?;
            let metadata =
                existing.metadata().context("Missing promoted metadata")?;
            anyhow::ensure!(
                existing.content_length() == Some(file.size) &&
                    existing.content_type() == Some(file.mime) &&
                    existing.checksum_sha256() == Some(file.checksum) &&
                    metadata.get("tenant").map(String::as_str) ==
                        Some(file.tenant) &&
                    metadata.get("filename").map(String::as_str) ==
                        Some(urlencoding::encode(file.name).as_ref()) &&
                    metadata.get("staging-source").map(String::as_str) ==
                        Some(file.source) &&
                    metadata.get("upload-sha256").map(String::as_str) ==
                        Some(file.checksum) &&
                    metadata.get("owner").map(String::as_str) ==
                        Some(file.owner) &&
                    metadata.get("purpose").map(String::as_str) ==
                        Some("pengolo"),
                "Conflicting file promotion"
            );
        }
        Ok(uploaded_at)
    }

    async fn delete_staging(&self, key: &str) -> Result<()> {
        self.purge_versions(&self.staging_bucket, key).await
    }

    async fn read(
        &self,
        key: &str,
        checksum: &str,
    ) -> Result<crate::application::ports::pengolo_store::FileChunks> {
        let mut object = self
            .client
            .get_object()
            .bucket(&self.destination_bucket)
            .key(key)
            .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
            .send()
            .await
            .context("File unavailable")?;
        anyhow::ensure!(
            object.checksum_sha256() == Some(checksum) &&
                object.metadata().is_some_and(|meta| meta
                    .get("purpose")
                    .map(String::as_str) ==
                    Some("pengolo") &&
                    meta.get("upload-sha256").map(String::as_str) ==
                        Some(checksum)),
            "Document identity changed"
        );
        Ok(Box::pin(
            async_stream::stream! {while let Some(chunk)=object.body.next().await {yield chunk.map_err(anyhow::Error::from);}},
        ))
    }

    async fn download_url(
        &self,
        key: &str,
        checksum: &str,
        ttl_seconds: u64,
    ) -> Result<String> {
        anyhow::ensure!(
            (1..=300).contains(&ttl_seconds),
            "Invalid file URL lifetime"
        );
        let object = self
            .client
            .head_object()
            .bucket(&self.destination_bucket)
            .key(key)
            .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
            .send()
            .await
            .context("Document unavailable")?;
        anyhow::ensure!(
            object.checksum_sha256() == Some(checksum) &&
                object.metadata().is_some_and(|meta| meta
                    .get("purpose")
                    .map(String::as_str) ==
                    Some("pengolo") &&
                    meta.get("upload-sha256").map(String::as_str) ==
                        Some(checksum)),
            "Document identity changed"
        );
        Ok(self
            .client
            .get_object()
            .bucket(&self.destination_bucket)
            .key(key)
            .set_version_id(object.version_id().map(str::to_owned))
            .response_content_disposition("attachment")
            .presigned(PresigningConfig::expires_in(Duration::from_secs(
                ttl_seconds,
            ))?)
            .await
            .context("File download unavailable")?
            .uri()
            .to_owned())
    }

    async fn delete(&self, key: &str) -> Result<()> {
        self.purge_versions(&self.destination_bucket, key).await
    }
}

impl S3Uploader {
    async fn purge_versions(&self, bucket: &str, key: &str) -> Result<()> {
        self.client
            .delete_object()
            .bucket(bucket)
            .key(key)
            .send()
            .await
            .context("File deletion unavailable")?;
        let mut marker: Option<String> = None;
        let mut version_marker: Option<String> = None;
        loop {
            let versions = self
                .client
                .list_object_versions()
                .bucket(bucket)
                .prefix(key)
                .set_key_marker(marker)
                .set_version_id_marker(version_marker)
                .send()
                .await
                .context("File version cleanup unavailable")?;
            for version in versions.versions() {
                if version.key() == Some(key) &&
                    let Some(id) = version.version_id()
                {
                    self.client
                        .delete_object()
                        .bucket(bucket)
                        .key(key)
                        .version_id(id)
                        .send()
                        .await
                        .context("File version deletion unavailable")?;
                }
            }
            for version in versions.delete_markers() {
                if version.key() == Some(key) &&
                    let Some(id) = version.version_id()
                {
                    self.client
                        .delete_object()
                        .bucket(bucket)
                        .key(key)
                        .version_id(id)
                        .send()
                        .await
                        .context("File marker deletion unavailable")?;
                }
            }
            if versions.is_truncated() != Some(true) {
                break;
            }
            marker = versions.next_key_marker().map(str::to_owned);
            version_marker =
                versions.next_version_id_marker().map(str::to_owned);
        }
        Ok(())
    }
}
