//! Integrity checks and bounded observation materialization.

#[cfg(test)]
mod contracts;

use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::router::ResolvedRoute;
use super::{Evidence, layers, parser};
use crate::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, InvalidRecord,
};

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
    let authentication_provenance = hints.authentication_provenance.as_ref();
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
            "subject": canonical_subject(v, tenant, false)?
        }));
    }

    if let Some(o) = owner {
        tuples.push(json!({
            "resource": resource,
            "relation": "owner",
            "subject": canonical_subject(o, tenant, true)?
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

/// Encode one enriched observation without performing a broker send.
#[async_trait]
pub trait FrameEncoder: Sync {
    /// Resolve the exact bundled or immutable writer for this publication.
    ///
    /// # Errors
    ///
    /// Distinguish invalid data from unavailable or conflicting schemas.
    async fn frame(
        &self,
        route: &ResolvedRoute,
        key: &str,
        record: &Value,
    ) -> Result<Vec<u8>>;
}

#[async_trait]
impl FrameEncoder for dyn EventProducer + '_ {
    async fn frame(
        &self,
        route: &ResolvedRoute,
        key: &str,
        record: &Value,
    ) -> Result<Vec<u8>> {
        if let Some(schema) = &route.published_schema {
            self.encode_versioned(
                &route.topic,
                schema,
                key,
                record,
                &route.identity,
            )
            .await
        } else {
            self.encode(
                &route.topic,
                route.schema_path.as_deref(),
                key,
                record,
                &route.identity,
            )
            .await
        }
    }
}

/// Read the admitted version and prepare every record before any publication.
///
/// # Errors
///
/// Only deterministic payload failures carry [InvalidRecord]. Propagate
/// storage, schema registration and authority failures for retry.
pub async fn prepare_batch(
    storage: &dyn BlobStorage,
    encoder: &(impl FrameEncoder + ?Sized),
    evidence: &Evidence,
    route: &ResolvedRoute,
    runtime: &AuthzHints,
) -> Result<Vec<(String, Vec<u8>)>> {
    let event = &evidence.event;
    let digest = evidence.digest.as_str();
    let ids = layers::observation_ids(event);
    let content = storage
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
        inject_authz(&mut record, runtime)
            .context("Failed to inject trusted authorization context")?;

        let encoded = encoder.frame(route, &observation_id, &record).await?;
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

#[cfg(test)]
mod tests {
    use anyhow::Result;
    use serde_json::json;

    use super::{canonical_subject, inject_authz};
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
        inject_authz(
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
            canonical_subject("alice", "tenant-a", true)?,
            "user:alice"
        );
        for subject in [
            "role:tenant-a/reviewers#member",
            "group:tenant-a/reviewers#member",
        ] {
            assert_eq!(
                canonical_subject(subject, "tenant-a", false)?,
                subject
            );
            assert!(canonical_subject(subject, "tenant-a", true).is_err());
        }
        for subject in [
            "group:tenant-b/reviewers#member",
            "role:tenant-ab/reviewers#member",
            "role:tenant-a/reviewers#writer",
            "user:alice#member",
            "user:",
            "user:alice bob",
        ] {
            assert!(canonical_subject(subject, "tenant-a", false).is_err());
        }
        Ok(())
    }

    #[test]
    fn authz_lineage_preserves_gateway_raw_resource() -> Result<()> {
        let mut record = json!({"id": "observation_1"});
        inject_authz(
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
