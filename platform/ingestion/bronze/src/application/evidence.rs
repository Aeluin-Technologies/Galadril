//! Immutable HEAD evidence and fresh per-attempt admission identity.

use anyhow::{Context, Result};

use crate::domain::models::FileEvent;
use crate::domain::permits::{PermitPhase, PermitRequest};
use crate::domain::ports::{AuthzHints, ObjectMetadata};

/// One verified object version shared by every permit phase.
pub struct Evidence {
    pub(super) event: FileEvent,
    pub(super) digest: String,
    hints: AuthzHints,
    attempt: String,
}

impl Evidence {
    /// Bind storage metadata before requesting a Gateway decision.
    ///
    /// # Errors
    ///
    /// Fails for conflicting versions or malformed authorization facts.
    pub fn bind(
        mut event: FileEvent,
        metadata: ObjectMetadata,
    ) -> Result<Self> {
        metadata.bind_event(&mut event)?;
        let hints = metadata.authorization;
        hints
            .require_trusted_ingestion(&event.key)
            .context("Untrusted or invalid ingestion delegation")?;
        let media = event
            .content_type
            .split(';')
            .next()
            .unwrap_or_default()
            .trim()
            .to_ascii_lowercase();
        anyhow::ensure!(!media.is_empty(), "Missing verified media type");
        event.content_type = media;
        Ok(Self {
            event,
            digest: metadata.sha256,
            hints,
            attempt: uuid::Uuid::new_v4().to_string(),
        })
    }

    /// Borrow the original storage marker and delegation for this phase.
    ///
    /// # Errors
    ///
    /// Rejects missing or inconsistent authorization facts.
    pub fn request(&self, phase: PermitPhase) -> Result<PermitRequest<'_>> {
        let event = &self.event;
        let hints = &self.hints;
        Ok(PermitRequest {
            tenant: hints.require_trusted_ingestion(&event.key)?,
            object_key: &event.key,
            etag: &event.e_tag,
            size: u64::try_from(event.size)?,
            media_type: &event.content_type,
            owner: hints.owner.as_deref().context("Missing admitted owner")?,
            issuer: hints
                .authentication_provenance
                .as_deref()
                .context("Missing admitted issuer")?,
            viewers: &hints.viewers,
            delegation_id: hints
                .delegation_id
                .as_deref()
                .context("Missing delegation")?,
            gol_admission: hints
                .gol_admission
                .as_deref()
                .context("Missing admission")?,
            sha256: &self.digest,
            attempt_id: self.attempt.clone(),
            phase,
        })
    }

    /// Project the renewed Gateway admission into the delivery only.
    ///
    /// # Errors
    ///
    /// Fails when the locator is empty, oversized or malformed.
    pub fn runtime(&self, locator: &str) -> Result<AuthzHints> {
        let mut runtime = self.hints.clone();
        runtime.gol_admission = Some(locator.to_owned());
        runtime.require_trusted_ingestion(&self.event.key)?;
        Ok(runtime)
    }
}

#[cfg(test)]
mod evidence_tests {
    use anyhow::Result;
    use chrono::Utc;

    use super::*;
    use crate::domain::ports::ObjectMetadata;

    #[test]
    fn never_replaces_journal_evidence_with_runtime_locator() -> Result<()> {
        let event = FileEvent {
            bucket: "lake".into(),
            key: "team/raw/a".into(),
            size: 0,
            e_tag: String::new(),
            content_type: String::new(),
            event_name: "s3:ObjectCreated:Copy".into(),
            received_at: Utc::now(),
        };
        let metadata = ObjectMetadata {
            sha256: "a".repeat(64),
            size: 17,
            e_tag: "\"v1\"".into(),
            content_type: Some("Text/Plain; charset=utf-8".into()),
            authorization: AuthzHints {
                tenant: Some("team".into()),
                viewers: Vec::new(),
                owner: Some("alex".into()),
                source_principal: Some("service:gateway".into()),
                permission: Some("ingest".into()),
                resource: Some("raw:team/raw/a".into()),
                authentication_provenance: Some("issuer".into()),
                delegation_id: Some("delegation".into()),
                gol_admission: Some("original".into()),
            },
        };
        let evidence = Evidence::bind(event, metadata)?;
        let read = evidence.request(PermitPhase::Read)?;
        assert!(evidence.runtime("").is_err());
        let runtime = evidence.runtime("renewed")?;
        assert_eq!(runtime.gol_admission.as_deref(), Some("renewed"));
        for phase in [
            PermitPhase::Publish,
            PermitPhase::Published,
            PermitPhase::Rejected,
        ] {
            let request = evidence.request(phase)?;
            assert_eq!(request.phase, phase);
            assert_eq!(request.attempt_id, read.attempt_id);
            assert_eq!(request.etag, "\"v1\"");
            assert_eq!(request.size, 17);
            assert_eq!(request.media_type, "text/plain");
            assert_eq!(request.gol_admission, "original");
        }
        Ok(())
    }
}
