use std::sync::Arc;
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

/// A storage client by itself cannot sign reads of raw attachments.
struct AdmittedAttachments {
    storage: Arc<S3Uploader>,
    journal: Arc<dyn crate::application::ports::upload_journal::UploadJournal>,
}

async fn admitted_attachment(
    journal: &dyn crate::application::ports::upload_journal::UploadJournal,
    tenant: &str,
    key: &str,
) -> Result<crate::domain::upload::Session> {
    use crate::domain::upload::State;
    let (ticket, _) = journal
        .by_object(tenant, key)
        .await?
        .context("Attachment not admitted")?;
    anyhow::ensure!(
        ticket.tenant == tenant &&
            ticket.object == key &&
            !ticket.object_etag.is_empty() &&
            matches!(
                ticket.state,
                State::Admitted | State::Publishing | State::Published
            ),
        "Attachment not admitted"
    );
    Ok(ticket)
}

impl S3Uploader {
    pub(crate) fn admitted_attachments(
        self: Arc<Self>,
        journal: Arc<
            dyn crate::application::ports::upload_journal::UploadJournal,
        >,
    ) -> impl AttachmentStore {
        AdmittedAttachments {
            storage: self,
            journal,
        }
    }
}

#[async_trait::async_trait]
impl AttachmentStore for AdmittedAttachments {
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
            let object_key = S3Uploader::validate_tenant_object_key(
                &attachment.object_key,
                tenant_id,
            )?;
            let ticket = admitted_attachment(
                self.journal.as_ref(),
                tenant_id,
                object_key,
            )
            .await?;
            let (etag, version) = self
                .storage
                .proven_copy(&ticket)
                .await?
                .context("Attachment unavailable")?;
            anyhow::ensure!(
                ticket.object_etag == etag,
                "Attachment revision changed"
            );
            S3Uploader::validate_attachment_metadata(
                attachment,
                Some(&ticket.file.mime),
                Some(ticket.file.size),
            )?;
            let url = self
                .storage
                .client
                .get_object()
                .bucket(&self.storage.destination_bucket)
                .key(object_key)
                .set_version_id(version)
                .presigned(presigning.clone())
                .await
                .context("Failed to sign attachment download")?
                .uri()
                .to_string();
            resolved.push(AgentAttachment {
                sha256: ticket.file.digest_hex()?,
                media_type: ticket.file.mime,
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::application::ports::upload_journal::UploadJournal;
    use crate::application::ports::upload_journal::fixture::Journal;
    use crate::domain::upload::{Session, State};

    #[tokio::test]
    async fn url_signing_requires_an_admitted_ticket_even_after_external_authorization()
    -> Result<()> {
        let journal = Journal::default();
        let mut row = Session::fixture();
        row.object = "tenant/raw/group/nonce/document.pdf".into();
        row.staging = "tenant/owner/group/nonce".into();
        row.object_etag = "revision".into();
        journal.reserve(&row, &Default::default()).await?;
        for state in [
            State::Reserved,
            State::Verifying,
            State::Promoting,
            State::Rejected,
            State::Cancelled,
        ] {
            row.state = state;
            journal.save(&mut row).await?;
            assert!(
                admitted_attachment(&journal, &row.tenant, &row.object)
                    .await
                    .is_err()
            );
        }
        row.state = State::Admitted;
        journal.save(&mut row).await?;
        assert!(
            admitted_attachment(&journal, "other", &row.object)
                .await
                .is_err()
        );
        assert_eq!(
            admitted_attachment(&journal, &row.tenant, &row.object)
                .await?
                .object,
            row.object
        );
        Ok(())
    }
}
