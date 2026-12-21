//! Exercise the real pinned router, integrity checks and projection at the
//! last boundary before encoding. The fixture has no broker or send port.

use std::sync::atomic::{AtomicUsize, Ordering};

use anyhow::{Context, Result, bail};
use async_trait::async_trait;
use bytes::Bytes;
use chrono::Utc;
use galadril_registry::source_release::SourceRelease;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::{Evidence, FrameEncoder, ResolvedRoute, prepare_batch};
use crate::application::router::PipelineRouter;
use crate::domain::models::FileEvent;
use crate::domain::permits::{DeliveryPermit, PermitPhase};
use crate::domain::ports::{
    AuthzHints, BlobStorage, InvalidRecord, ObjectMetadata, PipelineCatalog,
    PipelineIdentity, PublishedPipeline,
};

fn field<'a>(record: &'a Value, path: &str) -> Result<&'a Value> {
    record.pointer(path).context("missing projected field")
}

struct Publication(PublishedPipeline);

#[async_trait]
impl PipelineCatalog for Publication {
    fn authorize_tenant(&self, tenant: &str) -> Result<()> {
        assert_eq!(self.0.identity.tenant_id(), tenant);
        Ok(())
    }

    async fn published(&self, tenant: &str) -> Result<Vec<PublishedPipeline>> {
        self.authorize_tenant(tenant)?;
        Ok(vec![self.0.clone()])
    }
}

struct Object {
    key: &'static str,
    media: &'static str,
    bytes: &'static [u8],
}

#[async_trait]
impl BlobStorage for Object {
    async fn download_file(&self, key: &str, e_tag: &str) -> Result<Bytes> {
        assert_eq!(key, self.key);
        assert_eq!(e_tag, "\"version-1\"");
        Ok(Bytes::from_static(self.bytes))
    }

    async fn object_metadata(
        &self,
        bucket: &str,
        key: &str,
    ) -> Result<ObjectMetadata> {
        assert_eq!(bucket, "lake");
        assert_eq!(key, self.key);
        let (tenant, _) = key.split_once('/').context("missing tenant")?;
        Ok(ObjectMetadata {
            sha256: format!("{:x}", Sha256::digest(self.bytes)),
            size: i64::try_from(self.bytes.len())?,
            e_tag: "\"version-1\"".into(),
            content_type: Some(self.media.into()),
            authorization: AuthzHints {
                tenant: Some(tenant.into()),
                viewers: vec![format!("group:{tenant}/auditors#member")],
                owner: Some("operator".into()),
                source_principal: Some("service:gateway".into()),
                permission: Some("ingest".into()),
                resource: Some(format!("raw:{key}")),
                authentication_provenance: Some("issuer".into()),
                delegation_id: Some("delegation".into()),
                gol_admission: Some("original".into()),
            },
        })
    }
}

impl Object {
    async fn evidence(&self) -> Result<Evidence> {
        let event = FileEvent {
            bucket: "lake".into(),
            key: self.key.into(),
            size: 0,
            e_tag: "version-1".into(),
            content_type: "application/octet-stream".into(),
            event_name: "s3:ObjectCreated:Copy".into(),
            received_at: Utc::now(),
        };
        let metadata = self.object_metadata(&event.bucket, self.key).await?;
        Evidence::bind(event, metadata)
    }

    async fn route(&self, source: Value) -> Result<ResolvedRoute> {
        let evidence = self.evidence().await?;
        let read = evidence.request(PermitPhase::Read)?;
        let identity = PipelineIdentity::new(read.tenant, "ingest", "r7")?;
        let pin = DeliveryPermit {
            pipeline_id: "ingest".into(),
            revision_id: "r7".into(),
            source_id: "input".into(),
            gol_admission: "renewed".into(),
        };
        let publication = Publication(PublishedPipeline {
            identity,
            definition: json!({"sources": [source]}).to_string(),
        });
        let router = PipelineRouter::new(Box::new(publication), 1);
        router
            .admitted(read.tenant, read.object_key, read.media_type, &pin)
            .await
    }

    async fn project(&self, route: &ResolvedRoute) -> Result<Vec<Value>> {
        let evidence = self.evidence().await?;
        let runtime = evidence.runtime("renewed")?;
        let frames =
            prepare_batch(self, &Projection, &evidence, route, &runtime)
                .await?;
        let request = evidence.request(PermitPhase::Publish)?;
        assert_eq!(request.gol_admission, "original");
        let mut records = Vec::new();
        for (key, bytes) in frames {
            let record: Value = serde_json::from_slice(&bytes)?;
            assert!(!key.is_empty());
            assert_eq!(
                field(&record, "/observation/observation_id")?,
                key.as_str()
            );
            assert_eq!(field(&record, "/authz/tenant")?, request.tenant);
            assert_eq!(field(&record, "/authz/gol_admission")?, "renewed");
            assert_eq!(
                field(&record, "/authz/execution_identity")?,
                "service:intake"
            );
            assert_eq!(
                field(&record, "/authz/requested_resource")?,
                &json!(format!("raw:{}", self.key))
            );
            assert_eq!(
                field(&record, "/authz/tuples/1/subject")?,
                &json!(format!("group:{}/auditors#member", request.tenant))
            );
            assert_eq!(
                field(&record, "/storage_path")?,
                &json!(format!("s3://lake/{}", self.key))
            );
            assert_eq!(field(&record, "/source")?, route.source_id.as_str());
            records.push(record);
        }
        Ok(records)
    }
}

struct Projection;

#[async_trait]
impl FrameEncoder for Projection {
    async fn frame(
        &self,
        route: &ResolvedRoute,
        key: &str,
        record: &Value,
    ) -> Result<Vec<u8>> {
        assert_eq!(
            field(record, "/authz/tenant")?,
            route.identity.tenant_id()
        );
        assert_eq!(route.identity.pipeline_id(), "ingest");
        assert_eq!(route.identity.revision_id(), "r7");
        assert_eq!(
            field(record, "/observation/lineage/idempotency_key")?,
            key
        );
        Ok(serde_json::to_vec(record)?)
    }
}

#[tokio::test]
async fn csv_and_json_carry_only_the_admitted_projection() -> Result<()> {
    let csv = Object {
        key: "alpha/raw/finance/tx.csv",
        media: "text/csv",
        bytes: b"id,amount,currency,status\ntx_201,99.99,EUR,settled\ntx_202,450.00,USD,pending",
    };
    let route = csv
        .route(json!({
            "id": "input", "topic": "finance.gold.transactions",
            "match_pattern": "^alpha/raw/finance/", "parser": "csv",
            "schema_path": "schemas/transaction.avsc"
        }))
        .await?;
    assert_eq!(route.topic, "finance.gold.transactions");
    assert_eq!(
        route.schema_path.as_deref(),
        Some("schemas/transaction.avsc")
    );
    let records = csv.project(&route).await?;
    let [first, second] = records.as_slice() else {
        bail!("expected both CSV rows")
    };
    assert_eq!(field(first, "/id")?, "tx_201");
    assert_eq!(field(first, "/amount")?, &json!(99.99));
    assert_eq!(field(first, "/currency")?, "EUR");
    assert_eq!(field(first, "/observation/input_type")?, "TABULAR");
    assert_eq!(field(second, "/id")?, "tx_202");
    assert_eq!(field(second, "/amount")?, &json!(450.0));
    assert_eq!(field(second, "/status")?, "pending");
    assert_ne!(
        field(first, "/observation/observation_id")?,
        field(second, "/observation/observation_id")?
    );

    let audit = Object {
        key: "beta/raw/identity/audit.json",
        media: "application/json",
        bytes: br#"{"user_id":"usr_abc123","action":"login_attempt","risk_score":0.12,
            "authz":{"tenant":"alpha","gol_admission":"forged"}}"#,
    };
    let route = audit
        .route(json!({
            "id": "input", "topic": "iam.gold.events",
            "match_pattern": "^beta/raw/identity/", "parser": "json"
        }))
        .await?;
    assert_eq!(route.topic, "iam.gold.events");
    assert!(route.schema_path.is_none());
    let records = audit.project(&route).await?;
    let [event] = records.as_slice() else {
        bail!("expected one audit event")
    };
    assert_eq!(field(event, "/user_id")?, "usr_abc123");
    assert_eq!(field(event, "/action")?, "login_attempt");
    assert_eq!(field(event, "/risk_score")?, &json!(0.12));
    Ok(())
}

#[tokio::test]
async fn published_writer_and_lineage_override_upload_fields() -> Result<()> {
    let release: SourceRelease = serde_json::from_value(json!({
        "artifact_sha256": "a".repeat(64),
        "schema_path": "signalprobe/1.0/reading.avsc",
        "parser": "json", "source_kind": "signalprobe",
        "avro_json": include_str!("../../../tests/signalprobe_reading.avsc")
    }))?;
    let mut source = json!({
        "id": "input", "topic": "example.device.readings",
        "match_pattern": "^alpha/raw/device-events/",
        "schema_path": release.schema_path(), "parser": release.parser(),
        "source_kind": release.source_kind(), "group_id": "device-events",
        "content_types": ["application/json"],
        "capability_id": "signalprobe.input.events",
        "capability_version": "1.0.0"
    });
    release.compile_source(&mut source)?;
    let reading = Object {
        key: "alpha/raw/device-events/reading.json",
        media: "application/json",
        bytes: br#"{"count":18,"source":"forged","storage_path":"forged",
            "observation":{"source":{"source_kind":"forged"}}}"#,
    };
    let route = reading.route(source).await?;
    assert_eq!(route.topic, "example.device.readings");
    let writer = route.published_schema.as_ref().context("missing writer")?;
    assert_eq!(writer.identity(), release.source_schema());
    let records = reading.project(&route).await?;
    let [item] = records.as_slice() else {
        bail!("expected one reading")
    };
    assert_eq!(field(item, "/count")?, 18);
    assert_eq!(
        field(item, "/observation/source/source_kind")?,
        "signalprobe"
    );
    Ok(())
}

enum Failure {
    Invalid,
    Registry,
    Oversized,
    Empty,
}

struct SecondFrame {
    failure: Failure,
    calls: AtomicUsize,
}

#[async_trait]
impl FrameEncoder for SecondFrame {
    async fn frame(
        &self,
        _: &ResolvedRoute,
        _: &str,
        _: &Value,
    ) -> Result<Vec<u8>> {
        if self.calls.fetch_add(1, Ordering::Relaxed) == 0 {
            return Ok(vec![1]);
        }
        match self.failure {
            Failure::Invalid => Err(InvalidRecord.into()),
            Failure::Registry => bail!("registry unavailable"),
            Failure::Oversized => Ok(vec![0; 1024 * 1024]),
            Failure::Empty => Ok(Vec::new()),
        }
    }
}

#[tokio::test]
async fn late_encoding_failure_never_releases_the_first_frame() -> Result<()> {
    let object = Object {
        key: "alpha/raw/events/rows.json",
        media: "application/json",
        bytes: b"[{},{}]",
    };
    let route = object
        .route(json!({
            "id": "input", "topic": "events",
            "match_pattern": "^alpha/raw/", "parser": "json"
        }))
        .await?;
    let evidence = object.evidence().await?;
    let runtime = evidence.runtime("renewed")?;
    for failure in [
        Failure::Invalid,
        Failure::Oversized,
        Failure::Empty,
        Failure::Registry,
    ] {
        let deterministic = !matches!(failure, Failure::Registry);
        let encoder = SecondFrame {
            failure,
            calls: AtomicUsize::new(0),
        };
        let result =
            prepare_batch(&object, &encoder, &evidence, &route, &runtime)
                .await;
        let Err(error) = result else {
            bail!("partial batch released")
        };
        assert_eq!(encoder.calls.load(Ordering::Relaxed), 2);
        assert_eq!(error.is::<InvalidRecord>(), deterministic);
    }
    Ok(())
}

#[tokio::test]
async fn malformed_measurement_is_a_terminal_content_error() -> Result<()> {
    let object = Object {
        key: "alpha/raw/events/measurement.json",
        media: "application/json",
        bytes: b"{}",
    };
    let route = object
        .route(json!({
            "id": "input", "topic": "events",
            "match_pattern": "^alpha/raw/", "parser": "sensor_json"
        }))
        .await?;
    let Err(error) = object.project(&route).await else {
        bail!("missing sensor measurement accepted")
    };
    assert!(error.is::<InvalidRecord>());
    Ok(())
}

#[tokio::test]
async fn changed_download_is_retryable_and_never_encoded() -> Result<()> {
    let mut object = Object {
        key: "alpha/raw/events/rows.json",
        media: "application/json",
        bytes: b"{\"count\":1}",
    };
    let route = object
        .route(json!({
            "id": "input", "topic": "events",
            "match_pattern": "^alpha/raw/", "parser": "json"
        }))
        .await?;
    let evidence = object.evidence().await?;
    let runtime = evidence.runtime("renewed")?;
    let encoder = SecondFrame {
        failure: Failure::Invalid,
        calls: AtomicUsize::new(0),
    };
    for bytes in [b"{\"count\":2}".as_slice(), b"{}"] {
        object.bytes = bytes;
        let result =
            prepare_batch(&object, &encoder, &evidence, &route, &runtime)
                .await;
        let Err(error) = result else {
            bail!("changed download accepted")
        };
        assert!(!error.is::<InvalidRecord>());
        assert_eq!(encoder.calls.load(Ordering::Relaxed), 0);
    }
    Ok(())
}
