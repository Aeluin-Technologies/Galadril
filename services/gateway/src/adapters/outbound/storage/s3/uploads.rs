use std::time::Duration;

use anyhow::{Context, Result, bail};
use aws_sdk_s3::presigning::PresigningConfig;
use aws_sdk_s3::types::{MetadataDirective, TaggingDirective};

use super::S3Uploader;
use crate::application::ports::upload_store::{
    UploadFinalization, UploadStore,
};

impl S3Uploader {
    /// Generates a temporary presigned PUT URL targeting the staging bucket.
    pub async fn generate_presigned_upload_url(
        &self,
        key: &str,
        expires_in: Duration,
    ) -> Result<String> {
        Ok(self
            .client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(key)
            .presigned(PresigningConfig::expires_in(expires_in)?)
            .await
            .context("Failed to generate presigned PUT URL")?
            .uri()
            .to_string())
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
        let source = format!(
            "{}/{}",
            self.staging_bucket,
            urlencoding::encode(request.staging_key)
        );

        let mut copy = self
            .client
            .copy_object()
            .bucket(&self.destination_bucket)
            .key(destination_key)
            .copy_source(source)
            // REPLACE resets Content-Type as well as user metadata. Bind the
            // preserved MIME type to the exact source version read above.
            .copy_source_if_match(etag)
            .if_none_match("*")
            .set_content_type(staged.content_type().map(str::to_owned))
            .metadata_directive(MetadataDirective::Replace)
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
        self.client
            .put_object()
            .bucket(&self.staging_bucket)
            .key(key)
            .if_none_match("*")
            .content_type("text/plain")
            .body(control.into_bytes().into())
            .send()
            .await
            .context("Failed to stage partition control")?;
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

    /// Generates a temporary presigned PUT URL targeting the staging bucket.
    async fn presign_upload(
        &self,
        key: &str,
        expires_in: Duration,
    ) -> Result<String> {
        self.generate_presigned_upload_url(key, expires_in).await
    }

    /// Promotes one authenticated object into the tenant destination prefix.
    async fn finalize_upload(
        &self,
        request: UploadFinalization<'_>,
    ) -> Result<String> {
        self.finalize_object(request).await
    }
}
