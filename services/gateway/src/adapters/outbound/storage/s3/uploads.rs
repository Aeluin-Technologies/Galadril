use std::time::Duration;

use anyhow::{Context, Result, bail};
use aws_sdk_s3::presigning::PresigningConfig;
use aws_sdk_s3::types::{MetadataDirective, TaggingDirective};

use super::S3Uploader;
use crate::application::ports::upload_store::{
    UploadFinalization, UploadStore,
};

impl S3Uploader {
    pub(super) async fn proven_copy(
        &self,
        s: &crate::domain::upload::Session,
    ) -> Result<Option<(String, Option<String>)>> {
        let response = self
            .client
            .head_object()
            .bucket(&self.destination_bucket)
            .key(&s.object)
            .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
            .send()
            .await;
        let head=match response {
            Ok(value)=>value,
            Err(error) if error.as_service_error().is_some_and(aws_sdk_s3::operation::head_object::HeadObjectError::is_not_found)=>return Ok(None),
            Err(error)=>return Err(error).context("Promoted content unavailable")
        };
        let metadata =
            head.metadata().context("Missing promotion evidence")?;
        anyhow::ensure!(
            metadata.get("purpose").map(String::as_str) != Some("pengolo") &&
                head.checksum_sha256() == Some(s.file.checksum.as_str()) &&
                head.content_length() == Some(s.file.size) &&
                head.content_type() == Some(s.file.mime.as_str()) &&
                metadata.get("ingestion-sha256") ==
                    Some(&s.file.digest_hex()?) &&
                metadata.get("tenant") == Some(&s.tenant) &&
                metadata.get("owner") == Some(&s.owner) &&
                metadata.get("authz-delegation-id") == Some(&s.delegation) &&
                metadata.get("authz-issuer") == Some(&s.issuer) &&
                metadata.get("authz-origin").map(String::as_str) ==
                    Some("gateway") &&
                metadata.get("authz-permission").map(String::as_str) ==
                    Some("ingest") &&
                metadata.get("authz-resource") ==
                    Some(&format!("raw:{}", s.object)) &&
                metadata
                    .get("authz-gol-admission")
                    .is_some_and(|token| s.matches_admission(token)),
            "Conflicting promotion"
        );
        Ok(Some((
            head.e_tag()
                .filter(|v| !v.is_empty())
                .context("Missing promoted revision")?
                .to_owned(),
            head.version_id().map(str::to_owned),
        )))
    }

    /// Validates the staging capability against its exact destination scope.
    pub(super) fn validate_staging_key(
        key: &str,
        tenant: &str,
        user: &str,
        group: &str,
    ) -> Result<()> {
        let key = key.trim().trim_start_matches('/');

        let mut parts = key.split('/');

        let key_tenant = parts.next();
        let key_user = parts.next();
        let key_group = parts.next();
        let nonce = parts.next();

        match (key_tenant, key_user, key_group, nonce, parts.next()) {
            (
                Some(actual_tenant),
                Some(actual_user),
                Some(actual_group),
                Some(nonce),
                None,
            ) if actual_tenant == tenant &&
                actual_user == urlencoding::encode(user) &&
                actual_group == group &&
                nonce.len() == 32 &&
                nonce.bytes().all(|byte| byte.is_ascii_hexdigit()) =>
            {
                Ok(())
            },
            _ => {
                bail!(
                    "Staging object does not match authenticated upload scope"
                )
            },
        }
    }

    /// Resolves destination key and validates tenant isolation rules.
    pub(super) fn resolve_destination_key(
        dest_key: &str,
        tenant: &str,
    ) -> Result<String> {
        let key = dest_key.trim().trim_start_matches('/');
        let path_tenant = key.split_once('/').map(|(tenant, _)| tenant);

        match path_tenant {
            Some(actual) if tenant != actual => {
                bail!(
                    "Tenant mismatch in finalize operation. Context claims {tenant:?}, but target path requests {actual:?}",
                );
            },
            Some(_) => Ok(key.to_owned()),
            None => Ok(format!("{tenant}/{key}")),
        }
    }

    /// Copies one staged object while replacing untrusted metadata and tags.
    async fn copy_to_destination(
        &self,
        request: &UploadFinalization<'_>,
        destination_key: &str,
    ) -> Result<()> {
        let staged = self
            .client
            .head_object()
            .bucket(&self.staging_bucket)
            .key(request.staging_key)
            .send()
            .await
            .context("Staged upload metadata is unavailable")?;
        let etag = request.staging_revision;
        anyhow::ensure!(
            !etag.trim().is_empty() &&
                !request.gol_admission.trim().is_empty(),
            "Upload admission is unavailable"
        );
        anyhow::ensure!(
            staged.e_tag() == Some(etag),
            "Staged upload revision changed"
        );
        let mut source = format!(
            "{}/{}",
            self.staging_bucket,
            urlencoding::encode(request.staging_key)
        );

        if let Some(version) = staged.version_id() {
            source.push_str("?versionId=");
            source.push_str(&urlencoding::encode(version));
        }
        let mut copy = self
            .client
            .copy_object()
            .bucket(&self.destination_bucket)
            .key(destination_key)
            .copy_source(source)
            // REPLACE resets Content-Type as well as user metadata. Bind the
            // preserved MIME type to the exact source version read above.
            .copy_source_if_match(etag)
            .checksum_algorithm(aws_sdk_s3::types::ChecksumAlgorithm::Sha256)
            .if_none_match("*")
            .set_content_type(staged.content_type().map(str::to_owned))
            .metadata_directive(MetadataDirective::Replace)
            .metadata("ingestion-sha256", request.digest_hex)
            .metadata("tenant", request.tenant_id)
            .metadata("owner", request.user_id)
            .metadata("authz-origin", "gateway")
            .metadata("authz-permission", "ingest")
            .metadata("authz-resource", format!("raw:{destination_key}"))
            .metadata("authz-gol-admission", request.gol_admission)
            .metadata("authz-delegation-id", request.delegation_id);

        let issuer = request.authn_issuer.trim();
        if !issuer.is_empty() {
            copy = copy.metadata("authz-issuer", issuer);
        }

        if let Some(tags) = request
            .tagging_query
            .map(str::trim)
            .filter(|tags| !tags.is_empty())
        {
            copy = copy
                .tagging(tags)
                .tagging_directive(TaggingDirective::Replace);
        }

        let promoted = copy.send().await.with_context(|| {
            format!(
                "Failed to copy object from staging to destination path {:?}",
                destination_key,
            )
        })?;
        // The copy precondition covers the staging ETag. Storage can assign a
        // different ETag when it creates the destination object.
        anyhow::ensure!(
            promoted
                .copy_object_result()
                .and_then(|object| object.e_tag())
                .is_some_and(|etag| !matches!(etag.trim(), "" | "\"\"")),
            "Finalized upload revision is unavailable"
        );

        Ok(())
    }

    /// Deletes a staging object only after its destination copy succeeds.
    async fn delete_staging_object(&self, staging_key: &str) -> Result<()> {
        self.client
            .delete_object()
            .bucket(&self.staging_bucket)
            .key(staging_key)
            .send()
            .await
            .context(
                "Failed to delete object from staging bucket after copy",
            )?;

        Ok(())
    }

    /// Promotes an object with trusted metadata, then purges its staging copy.
    async fn finalize_object(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String> {
        let destination_key = Self::resolve_destination_key(
            request.destination_key,
            request.tenant_id,
        )?;
        let group = destination_key
            .split('/')
            .nth(2)
            .filter(|value| !value.is_empty())
            .context("Destination raw group is missing")?;
        Self::validate_staging_key(
            request.staging_key,
            request.tenant_id,
            request.user_id,
            group,
        )?;

        self.copy_to_destination(&request, &destination_key).await?;
        self.delete_staging_object(request.staging_key).await?;

        Ok(destination_key)
    }
}

#[async_trait::async_trait]
impl UploadStore for S3Uploader {
    async fn stage_control(&self, key: &str, control: String) -> Result<()> {
        self.stage_bytes(key, "text/plain", control.into_bytes())
            .await
    }

    async fn stage_bytes(
        &self,
        key: &str,
        mime: &str,
        bytes: Vec<u8>,
    ) -> Result<()> {
        use base64::Engine as _;
        use sha2::Digest as _;
        let checksum = base64::engine::general_purpose::STANDARD
            .encode(sha2::Sha256::digest(&bytes));
        let staged = self
            .client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(key)
            .if_none_match("*")
            .content_type(mime)
            .checksum_sha256(&checksum)
            .body(bytes.into())
            .send()
            .await;
        if staged.is_err() {
            let existing = self
                .client
                .head_object()
                .bucket(&self.staging_bucket)
                .key(key)
                .checksum_mode(aws_sdk_s3::types::ChecksumMode::Enabled)
                .send()
                .await
                .context("Failed to stage quarantined object")?;
            anyhow::ensure!(
                existing.checksum_sha256() == Some(checksum.as_str()) &&
                    existing.content_type() == Some(mime),
                "Quarantine staging conflict"
            );
        }
        Ok(())
    }

    async fn staging_revision(&self, staging_key: &str) -> Result<String> {
        let staged = self
            .client
            .head_object()
            .bucket(&self.staging_bucket)
            .key(staging_key)
            .send()
            .await
            .context("Staged upload is unavailable")?;
        staged
            .e_tag()
            .filter(|etag| !etag.trim().is_empty())
            .map(str::to_owned)
            .context("Staged upload revision is unavailable")
    }

    async fn presign_upload(
        &self,
        key: &str,
        expires_in: Duration,
        file: &crate::domain::upload::Declaration,
        audience: crate::application::ports::upload_store::UploadAudience,
    ) -> Result<(String, std::collections::BTreeMap<String, String>)> {
        file.validate()?;
        use crate::application::ports::upload_store::UploadAudience;
        let client = match audience {
            UploadAudience::Interactive => &self.upload_client,
            UploadAudience::Extension => &self.client,
        };
        let request = client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(key)
            .if_none_match("*")
            .content_type(&file.mime)
            .content_length(file.size)
            .checksum_sha256(&file.checksum)
            .presigned(PresigningConfig::expires_in(expires_in)?)
            .await
            .context("File upload unavailable")?;
        let headers = request
            .headers()
            .filter(|(k, _)| {
                k.starts_with("x-amz-") ||
                    matches!(*k, "content-type" | "if-none-match")
            })
            .map(|(k, v)| (k.to_owned(), v.to_owned()))
            .collect();
        Ok((request.uri().to_owned(), headers))
    }

    async fn inspect(&self, s: &crate::domain::upload::Session) -> Result<()> {
        let response = self
            .client
            .get_object()
            .bucket(&self.staging_bucket)
            .key(&s.staging)
            .if_match(&s.staging_etag)
            .send()
            .await
            .context("Staged content unavailable")?;
        anyhow::ensure!(
            response.content_length() == Some(s.file.size) &&
                response.content_type() == Some(s.file.mime.as_str()),
            "Upload metadata mismatch"
        );
        crate::adapters::outbound::inspection::inspect(
            self.controls.as_ref(),
            crate::application::ports::upload_inspection::InspectionScope {
                tenant: &s.tenant,
                actor: &s.owner,
                object: &s.staging,
            },
            &s.file.mime,
            s.file.size,
            &s.file.checksum,
            response.body,
        )
        .await
    }

    async fn promoted(
        &self,
        s: &crate::domain::upload::Session,
    ) -> Result<Option<String>> {
        Ok(self.proven_copy(s).await?.map(|(etag, _)| etag))
    }

    async fn purge_unadmitted(
        &self,
        s: &crate::domain::upload::Session,
    ) -> Result<()> {
        Self::validate_staging_key(&s.staging, &s.tenant, &s.owner, &s.group)?;
        let (_, nonce) = s
            .staging
            .rsplit_once('/')
            .context("Missing staging nonce")?;
        anyhow::ensure!(
            s.pending_cleanup() &&
                s.object ==
                    format!(
                        "{}/raw/{}/{nonce}/{}",
                        s.tenant, s.group, s.file.name
                    ),
            "Invalid cleanup target"
        );
        let Some((etag, version)) = self.proven_copy(s).await? else {
            return Ok(());
        };
        anyhow::ensure!(
            s.object_etag.is_empty() || s.object_etag == etag,
            "Promotion revision changed"
        );
        self.client
            .delete_object()
            .bucket(&self.destination_bucket)
            .key(&s.object)
            .set_version_id(version)
            .if_match(etag)
            .send()
            .await
            .context("Promotion deletion deferred")?;
        Ok(())
    }

    async fn discard(&self, key: &str) -> Result<()> {
        self.delete_staging_object(key).await
    }

    /// Promotes one authenticated object into the tenant destination prefix.
    async fn finalize_upload(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String> {
        self.finalize_object(request).await
    }
}
