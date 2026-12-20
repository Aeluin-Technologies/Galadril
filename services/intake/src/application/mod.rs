//! Galadril application logic linking multi-tenant routing, transformation and
//! streaming.

pub mod layers;
pub mod parser;
pub mod pipeline;
pub mod router;

use std::time::{Duration, Instant};

use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tracing::Instrument as _;

use crate::application::router::{PipelineRouter, ResolvedRoute};
use crate::domain::models::FileEvent;
use crate::domain::permits::{IngestionPermit, PermitPhase, PermitRequest};
use crate::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, IngestionServicePort,
    InvalidRecord, RetiredObject,
};

/// Standard event processor wrapping I/O bridges and dynamic tenant routing.
pub struct IngestionService {
    storage: Box<dyn BlobStorage>,
    producer: Box<dyn EventProducer>,
    router: PipelineRouter,
    permits: Box<dyn IngestionPermit>,
}

impl IngestionService {
    /// Create a new [`IngestionService`].
    pub fn new(
        storage: Box<dyn BlobStorage>,
        producer: Box<dyn EventProducer>,
        router: PipelineRouter,
        permits: Box<dyn IngestionPermit>,
    ) -> Self {
        Self {
            storage,
            producer,
            router,
            permits,
        }
    }

    fn canonical_subject(
        value: &str,
        tenant: &str,
        owner_only: bool,
    ) -> Result<String> {
        let value = value.trim();
        if value.is_empty() || value.chars().any(char::is_whitespace) {
            anyhow::bail!("authorization subject is invalid");
        }
        let typed = if value.starts_with("user:") ||
            value.starts_with("role:") ||
            value.starts_with("group:")
        {
            value.to_owned()
        } else {
            format!("user:{value}")
        };
        let (subject, relation) = typed
            .split_once('#')
            .map_or((typed.as_str(), None), |(subject, relation)| {
                (subject, Some(relation))
            });
        let (subject_type, subject_id) = subject
            .split_once(':')
            .context("authorization subject type is required")?;
        if subject_id.is_empty() || (owner_only && subject_type != "user") {
            anyhow::bail!("authorization subject type is not allowed");
        }
        match subject_type {
            "user" if relation.is_none() => {},
            "role" | "group"
                if !owner_only &&
                    relation == Some("member") &&
                    subject_id.starts_with(&format!("{tenant}/")) => {},
            _ => anyhow::bail!("authorization subject relation is invalid"),
        }
        Ok(typed)
    }

    fn inject_authz(record: &mut Value, hints: &AuthzHints) -> Result<()> {
        let resource = hints
            .resource
            .as_deref()
            .context("Trusted object resource is missing")?;
        let key = resource
            .strip_prefix("raw:")
            .context("Trusted object resource is invalid")?;
        let tenant = hints.require_trusted_ingestion(key)?;
        let viewers = &hints.viewers;
        let owner = hints.owner.as_ref();
        let authentication_provenance =
            hints.authentication_provenance.as_ref();
        let delegation_id = hints.delegation_id.as_ref();
        let obj = record
            .as_object_mut()
            .ok_or_else(|| anyhow!("record is not a JSON object"))?;

        let expected_prefix = format!("raw:{tenant}/");
        if !resource.starts_with(&expected_prefix) {
            anyhow::bail!("authorization resource crosses tenant boundary");
        }

        let mut tuples = Vec::with_capacity(viewers.len() + 2);

        tuples.push(json!({
            "resource": resource,
            "relation": "parent",
            "subject": format!("tenant:{tenant}")
        }));

        for v in viewers {
            tuples.push(json!({
                "resource": resource,
                "relation": "reader",
                "subject": Self::canonical_subject(v, tenant, false)?
            }));
        }

        if let Some(o) = owner {
            tuples.push(json!({
                "resource": resource,
                "relation": "owner",
                "subject": Self::canonical_subject(o, tenant, true)?
            }));
        }

        obj.insert(
            "authz".to_string(),
            json!({
                "tenant": tenant,
                "tuples": tuples,
                "source_principal": "service:intake",
                "execution_identity": "service:intake",
                "initiating_actor": owner.map_or("unknown", String::as_str),
                "authentication_provenance": authentication_provenance,
                "delegation_id": delegation_id,
                "gol_admission": hints.gol_admission,
                "requested_permission": "materialize",
                "requested_resource": resource
            }),
        );

        Ok(())
    }
}

#[async_trait]
impl IngestionServicePort for IngestionService {
    async fn process(&self, event: FileEvent) -> Result<()> {
        let span = tracing::info_span!(
            "intake.process_object",
            pipeline = "intake",
            step = "validate_and_route",
            trace_id = tracing::field::Empty,
            span_id = tracing::field::Empty,
        );
        self.ingest(event).instrument(span).await
    }
}

impl IngestionService {
    async fn ingest(&self, mut event: FileEvent) -> Result<()> {
        crate::telemetry::record_current_trace_identifiers();

        let metadata = match self
            .storage
            .object_metadata(&event.bucket, &event.key)
            .await
        {
            Ok(metadata) => metadata,
            Err(error) if error.is::<RetiredObject>() => {
                tracing::info!(
                    event.name = "ingestion.notification.retired",
                    "Confirmed absent object skipped"
                );
                return Ok(());
            },
            Err(error) => {
                return Err(error)
                    .context("Failed to inspect finalized object");
            },
        };
        metadata.bind_event(&mut event)?;
        let hints = &metadata.authorization;
        let tenant = hints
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
        event.content_type.clone_from(&media);
        let mut request = PermitRequest {
            tenant,
            object_key: &event.key,
            etag: &event.e_tag,
            size: u64::try_from(event.size)?,
            media_type: &media,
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
            sha256: &metadata.sha256,
            attempt_id: uuid::Uuid::new_v4().to_string(),
            phase: PermitPhase::Read,
        };
        let Some(pin) = self.permits.authorize(&request).await? else {
            tracing::info!(
                event.name = "ingestion.admission.skipped",
                "No authorized delivery"
            );
            return Ok(());
        };
        let mut runtime = hints.clone();
        runtime.gol_admission = Some(pin.gol_admission.clone());
        runtime.require_trusted_ingestion(&event.key)?;
        let route = self
            .router
            .admitted(tenant, &event.key, &media, &pin)
            .await?;
        let records = match self
            .prepare(&event, &route, &runtime, request.sha256)
            .await
        {
            Ok(records) => records,
            Err(error) if error.is::<InvalidRecord>() => {
                request.phase = PermitPhase::Rejected;
                if let Some(receipt) = self.permits.authorize(&request).await?
                {
                    anyhow::ensure!(
                        pin.same_route(&receipt),
                        "Mismatched rejection route"
                    );
                }
                tracing::warn!(
                    event.name = "intake.records.rejected",
                    "Object violates its delivery contract"
                );
                return Ok(());
            },
            Err(error) => return Err(error),
        };
        request.phase = PermitPhase::Publish;
        let mut checked = Instant::now();
        let count = records.len();
        for (ordinal, (observation_id, encoded)) in
            records.into_iter().enumerate()
        {
            if ordinal % 32 == 0 || checked.elapsed() >= Duration::from_secs(1)
            {
                let Some(grant) = self.permits.authorize(&request).await?
                else {
                    tracing::info!(
                        event.name = "ingestion.admission.revoked",
                        "Delivery revoked"
                    );
                    return Ok(());
                };
                anyhow::ensure!(
                    pin.same_route(&grant),
                    "Admitted deployment changed"
                );
                checked = Instant::now();
            }
            let published = self
                .producer
                .deliver(
                    &route.topic,
                    &observation_id,
                    &encoded,
                    &route.identity,
                )
                .await;
            published.with_context(|| {
                format!(
                    "Broker publication failure for pipeline {}",
                    route.identity.execution_identity()
                )
            })?;
        }
        request.phase = PermitPhase::Published;
        if let Some(receipt) = self.permits.authorize(&request).await? {
            anyhow::ensure!(
                pin.same_route(&receipt),
                "Mismatched completion route"
            );
        }
        tracing::info!(
            event.name = "intake.records.published",
            records = count,
            "validated observations published"
        );
        Ok(())
    }

    /// Consume every input row before the first publish reservation. Preserve
    /// failures of storage, schema registration and authority as retryable.
    async fn prepare(
        &self,
        event: &FileEvent,
        route: &ResolvedRoute,
        runtime: &AuthzHints,
        digest: &str,
    ) -> Result<Vec<(String, Vec<u8>)>> {
        let ids = layers::observation_ids(event);
        let content = self
            .storage
            .download_file(&event.key, &event.e_tag)
            .await
            .context("Admitted content unavailable")?;
        anyhow::ensure!(
            content.len() == usize::try_from(event.size)?,
            "Admitted byte length changed"
        );
        // Hashing and parsing are bounded but CPU-heavy, even for reference
        // parsers whose payload should never be copied to Kafka.
        let expected = digest.to_owned();
        let parser = route.parser.clone();
        let version = event.clone();
        let records = tokio::task::spawn_blocking(move || -> Result<_> {
            anyhow::ensure!(
                format!("{:x}", Sha256::digest(&content)) == expected,
                "Admitted content changed"
            );
            parser::parse_content(
                &parser,
                &content,
                &parser::ParseContext {
                    key: &version.key,
                    bucket: &version.bucket,
                    media_type: &version.content_type,
                },
            )
            .map_err(|_| InvalidRecord.into())
        })
        .await??;
        anyhow::ensure!(!records.is_empty(), InvalidRecord);
        let trace = crate::telemetry::current_trace_metadata();
        let mut frames = Vec::with_capacity(records.len());
        let mut remaining = 128 * 1024 * 1024_usize;
        for (ordinal, mut record) in records.into_iter().enumerate() {
            let observation_id = layers::enrich_record(
                &mut record,
                event,
                route,
                &ids,
                &trace,
                ordinal,
                digest,
            )
            .map_err(|_| InvalidRecord)?;
            Self::inject_authz(&mut record, runtime)
                .context("Failed to inject trusted authorization context")?;

            let encoded = if let Some(schema) = &route.published_schema {
                self.producer
                    .encode_versioned(
                        &route.topic,
                        schema,
                        &observation_id,
                        &record,
                        &route.identity,
                    )
                    .await
            } else {
                self.producer
                    .encode(
                        &route.topic,
                        route.schema_path.as_deref(),
                        &observation_id,
                        &record,
                        &route.identity,
                    )
                    .await
            }?;
            // Consume each parsed row in place. Retain only final wire frames
            // and leave space for Kafka headers under the default 1 MiB cap.
            anyhow::ensure!(
                (1..=960 * 1024).contains(&encoded.len()),
                InvalidRecord
            );
            remaining =
                remaining.checked_sub(encoded.len()).ok_or(InvalidRecord)?;
            frames.push((observation_id, encoded));
            if ordinal % 32 == 31 {
                tokio::task::yield_now().await;
            }
        }
        Ok(frames)
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;
    use serde_json::json;

    use super::IngestionService;
    use crate::domain::ports::AuthzHints;

    fn trusted(resource: &str, admission: &str) -> AuthzHints {
        AuthzHints {
            tenant: Some("tenant-a".to_owned()),
            viewers: Vec::new(),
            owner: Some("alice".to_owned()),
            source_principal: Some("service:gateway".to_owned()),
            permission: Some("ingest".to_owned()),
            resource: Some(resource.to_owned()),
            authentication_provenance: Some(
                "https://issuer.example".to_owned(),
            ),
            delegation_id: Some("delegation_1".to_owned()),
            gol_admission: Some(admission.to_owned()),
        }
    }

    #[test]
    fn authz_replaces_payload_admission_with_gateway_metadata() -> Result<()> {
        let mut record = json!({"authz": {"gol_admission": "forged"}});
        IngestionService::inject_authz(
            &mut record,
            &trusted("raw:tenant-a/source/object", "gateway-admission"),
        )?;
        assert_eq!(
            record.pointer("/authz/gol_admission"),
            Some(&json!("gateway-admission"))
        );
        assert!(
            !format!(
                "{:?}",
                trusted("raw:tenant-a/source/object", "secret-admission")
            )
            .contains("secret-admission")
        );
        Ok(())
    }

    #[test]
    fn delegation_accepts_only_local_members_and_user_owners() -> Result<()> {
        assert_eq!(
            IngestionService::canonical_subject("alice", "tenant-a", true)?,
            "user:alice"
        );
        for subject in [
            "role:tenant-a/reviewers#member",
            "group:tenant-a/reviewers#member",
        ] {
            assert_eq!(
                IngestionService::canonical_subject(
                    subject, "tenant-a", false
                )?,
                subject
            );
            assert!(
                IngestionService::canonical_subject(subject, "tenant-a", true)
                    .is_err()
            );
        }
        for subject in [
            "group:tenant-b/reviewers#member",
            "role:tenant-ab/reviewers#member",
            "role:tenant-a/reviewers#writer",
            "user:alice#member",
            "user:",
            "user:alice bob",
        ] {
            assert!(
                IngestionService::canonical_subject(
                    subject, "tenant-a", false
                )
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn authz_lineage_preserves_gateway_raw_resource() -> Result<()> {
        let mut record = json!({"id": "observation_1"});
        IngestionService::inject_authz(
            &mut record,
            &trusted(
                "raw:tenant-a/raw/default/report.txt",
                "gateway-admission",
            ),
        )?;
        assert_eq!(
            record.pointer("/authz/requested_resource"),
            Some(&json!("raw:tenant-a/raw/default/report.txt"))
        );
        assert_eq!(
            record.pointer("/authz/tuples/0/resource"),
            Some(&json!("raw:tenant-a/raw/default/report.txt"))
        );
        Ok(())
    }
}
