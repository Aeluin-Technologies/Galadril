use std::time::Duration;

use anyhow::{Context, Result, bail};
use aws_sdk_s3::presigning::PresigningConfig;

use super::S3Uploader;
use crate::application::ports::attachment_store::AttachmentStore;
use crate::application::ports::conversation_agent::AgentAttachment;
use crate::application::ports::conversation_store::{
    AttachmentKind, MessageAttachment,
};

pub(super) const MAX_ATTACHMENT_BYTES: i64 = 25 * 1024 * 1024;

impl S3Uploader {
    /// Rejects object keys that are outside the exact tenant namespace.
    pub(super) fn validate_tenant_object_key<'a>(
        key: &'a str,
        tenant_id: &str,
    ) -> Result<&'a str> {
        anyhow::ensure!(
            key == key.trim() &&
                !key.starts_with('/') &&
                !key.split('/').any(|part| matches!(part, "" | "." | "..")),
            "Invalid attachment key"
        );
        let normalized = key;
        match normalized.split_once('/') {
            Some((tenant, _)) if tenant == tenant_id => Ok(normalized),
            _ => {
                bail!("Attachment object is outside the authenticated tenant")
            },
        }
    }

    /// Validates bounded S3 metadata against the declared Scribe media kind.
    pub(super) fn validate_attachment_metadata(
        attachment: &MessageAttachment,
        content_type: Option<&str>,
        content_length: Option<i64>,
    ) -> Result<()> {
        let content_length = content_length
            .context("Attachment is missing its S3 content length")?;
        if !(1..=MAX_ATTACHMENT_BYTES).contains(&content_length) {
            bail!(
                "Attachment size must be between 1 and {MAX_ATTACHMENT_BYTES} bytes"
            );
        }
        let content_type = content_type
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .context("Attachment is missing its S3 content type")?;
        let required_prefix = match attachment.kind {
            AttachmentKind::Image => "image/",
            AttachmentKind::Audio => "audio/",
            AttachmentKind::Document => "application/pdf",
        };
        if !(match attachment.kind {
            AttachmentKind::Document => {
                content_type.eq_ignore_ascii_case(required_prefix)
            },
            _ => content_type.get(..required_prefix.len()).is_some_and(
                |prefix| prefix.eq_ignore_ascii_case(required_prefix),
            ),
        }) {
            bail!("Attachment content type does not match its media kind");
        }
        if let Some(expected) = attachment.size_bytes &&
            content_length != expected
        {
            bail!("Attachment size does not match durable object metadata");
        }
        if let Some(expected) = attachment.content_type.as_deref() &&
            !content_type.eq_ignore_ascii_case(expected.trim())
        {
            bail!(
                "Attachment media type does not match durable object metadata"
            );
        }
        Ok(())
    }
}

#[async_trait::async_trait]
impl AttachmentStore for S3Uploader {
    /// Validates tenant metadata and returns read-only, short-lived S3 URLs.
    async fn resolve_for_scribe(
        &self,
        tenant_id: &str,
        _user_id: &str,
        attachments: &[MessageAttachment],
        expires_in: Duration,
    ) -> Result<Vec<AgentAttachment>> {
        let presigning = PresigningConfig::expires_in(expires_in)?;
        let mut resolved = Vec::with_capacity(attachments.len());
        for attachment in attachments {
            let object_key = Self::validate_tenant_object_key(
                &attachment.object_key,
                tenant_id,
            )?;
            let head = self
                .client
                .head_object()
                .bucket(&self.destination_bucket)
                .key(object_key)
                .send()
                .await
                .with_context(|| {
                    format!(
                        "Failed to validate attachment object {object_key:?}"
                    )
                })?;
            let metadata = head.metadata().context(
                "Attachment is missing Gateway authorization metadata",
            )?;
            if metadata.get("purpose").map(String::as_str) == Some("pengolo") ||
                metadata.get("tenant").map(String::as_str) !=
                    Some(tenant_id) ||
                metadata.get("authz-origin").map(String::as_str) !=
                    Some("gateway")
            {
                bail!("Attachment authorization metadata is invalid");
            }
            Self::validate_attachment_metadata(
                attachment,
                head.content_type(),
                head.content_length(),
            )?;
            let url = self
                .client
                .get_object()
                .bucket(&self.destination_bucket)
                .key(object_key)
                .presigned(presigning.clone())
                .await
                .context("Failed to sign attachment download")?
                .uri()
                .to_string();
            resolved.push(AgentAttachment {
                kind: match attachment.kind {
                    AttachmentKind::Image => AttachmentKind::Image,
                    AttachmentKind::Audio => AttachmentKind::Audio,
                    AttachmentKind::Document => AttachmentKind::Document,
                },
                url,
            });
        }
        Ok(resolved)
    }
}
