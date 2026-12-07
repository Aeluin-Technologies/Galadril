//! Galadril application logic linking multi-tenant routing, transformation and
//! streaming.

pub mod layers;
pub mod parser;
pub mod pipeline;
pub mod router;

use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use serde_json::{Value, json};
use tracing::Instrument as _;

use crate::application::router::{EventRoutes, PipelineRouter};
use crate::domain::models::FileEvent;
use crate::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, IngestionServicePort,
};

/// Standard event processor wrapping I/O bridges and dynamic tenant routing.
pub struct IngestionService {
    storage: Box<dyn BlobStorage>,
    producer: Box<dyn EventProducer>,
    router: PipelineRouter,
}

impl IngestionService {
    /// Create a new [`IngestionService`].
    pub fn new(
        storage: Box<dyn BlobStorage>,
        producer: Box<dyn EventProducer>,
        router: PipelineRouter,
    ) -> Self {
        Self {
            storage,
            producer,
            router,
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
            storage.bucket = %event.bucket,
            storage.key = %event.key,
            pipeline = "intake",
            step = "validate_and_route",
            entity_id = %event.key,
            trace_id = tracing::field::Empty,
            span_id = tracing::field::Empty,
        );
        self.ingest(event).instrument(span).await
    }
}

impl IngestionService {
    async fn ingest(&self, mut event: FileEvent) -> Result<()> {
        crate::telemetry::record_current_trace_identifiers();
        let trace = crate::telemetry::current_trace_metadata();
        let metadata = self
            .storage
            .object_metadata(&event.bucket, &event.key)
            .await
            .with_context(|| {
                format!(
                    "Failed to inspect finalized object s3://{}/{}",
                    event.bucket, event.key
                )
            })?;
        let hints = &metadata.authorization;
        let tenant = hints
            .require_trusted_ingestion(&event.key)
            .context("Untrusted or invalid ingestion delegation")?;
        metadata.bind_event(&mut event)?;
        let bucket = &event.bucket;
        let key = &event.key;
        tracing::info!(
            event.name = "security.context.accepted",
            tenant_id = tenant,
            actor_id = hints.owner.as_deref().unwrap_or("unknown"),
            delegation_id =
                hints.delegation_id.as_deref().unwrap_or("unknown"),
            permission = "ingest",
            resource_id = key,
            execution_identity = "service:intake",
            "accepted scoped ingestion delegation"
        );

        let routes = match self
            .router
            .resolve_event_routes(tenant, key, &event.content_type)
            .await
        {
            Ok(EventRoutes::Matched(routes)) => routes,
            Ok(EventRoutes::NoMatch) => {
                tracing::info!(
                    event.name = "pipeline.route.no_match",
                    "authorized object has no published source route"
                );
                return Ok(());
            },
            Err(err) => {
                tracing::warn!(
                    event.name = "pipeline.route.rejected",
                    ?err,
                    tenant = %tenant,
                    file = format!("s3://{bucket}/{key}"),
                    "published source routing failed"
                );
                return Err(err);
            },
        };

        let ids = layers::observation_ids(&event);
        tracing::info!(
            event.name = "intake.source.preserved",
            ingestion_id = %ids.ingestion_id,
            storage.uri = format!("s3://{bucket}/{key}"),
            "raw object retained as the ingestion source"
        );

        let content = if routes
            .iter()
            .any(|route| parser::requires_content(&route.parser))
        {
            self.storage
                .download_file(key, &event.e_tag)
                .await
                .with_context(|| {
                    format!(
                        "Expected object version is inaccessible for {key}"
                    )
                })?
        } else {
            bytes::Bytes::new()
        };

        let mut records_published = 0_usize;
        for route in &routes {
            let mut records = parser::parse_content(
                &route.parser,
                &content,
                &parser::ParseContext {
                    key,
                    bucket,
                    media_type: &event.content_type,
                },
            )
            .with_context(|| {
                format!("Parser '{}' failed on resource {key}", route.parser)
            })?;

            for (ordinal, record) in records.iter_mut().enumerate() {
                let observation_id = layers::enrich_record(
                    record, &event, route, &ids, &trace, ordinal,
                )
                .with_context(|| {
                    format!("Observation validation failed for {key}")
                })?;
                Self::inject_authz(record, hints).context(
                    "Failed to inject trusted authorization context",
                )?;

                let published = if let Some(schema) = &route.published_schema {
                    self.producer
                        .publish_versioned(
                            &route.topic,
                            schema,
                            &observation_id,
                            record,
                            &route.identity,
                        )
                        .await
                } else {
                    self.producer
                        .publish(
                            &route.topic,
                            route.schema_path.as_deref(),
                            &observation_id,
                            record,
                            &route.identity,
                        )
                        .await
                };
                published.with_context(|| {
                    format!(
                        "Broker publication failure for pipeline {}",
                        route.identity.execution_identity()
                    )
                })?;
                records_published += 1;
            }
        }

        tracing::info!(
            event.name = "intake.records.published",
            ingestion_id = %ids.ingestion_id,
            records = records_published,
            pipelines = routes.len(),
            "validated observations published"
        );

        Ok(())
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
