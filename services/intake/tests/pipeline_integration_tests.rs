//! Integration testing suite for the `intake` processing pipeline.

use anyhow::Result;
use async_trait::async_trait;
use bytes::Bytes;
use chrono::Utc;
use galadril_registry::source_release::SourceRelease;
use intake::application::IngestionService;
use intake::application::router::PipelineRouter;
use intake::domain::models::FileEvent;
use intake::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, IngestionServicePort,
    ObjectMetadata, PipelineCatalog, PipelineIdentity, PublishedAvro,
    PublishedPipeline,
};
use mockall::mock;
use serde_json::{Value, json};

mock! {
    /// Mock implementation of the BlobStorage port matching exact trait declaration bounds.
    pub BlobStorageMock {}

    #[async_trait]
    impl BlobStorage for BlobStorageMock {
        async fn download_file(&self, key: &str, e_tag: &str) -> Result<Bytes>;
        async fn object_metadata(&self, bucket: &str, key: &str) -> Result<ObjectMetadata>;
    }
}

mock! {
    /// Mock implementation of the EventProducer port matching exact trait declaration bounds.
    pub EventProducerMock {}

    #[async_trait]
    impl EventProducer for EventProducerMock {
        #[mockall::concretize]
        async fn publish(&self, topic: &str, schema_path: Option<&str>, key: &str, payload: &Value, identity: &PipelineIdentity) -> Result<()>;
        async fn publish_versioned(&self, topic: &str, schema: &PublishedAvro, key: &str, payload: &Value, identity: &PipelineIdentity) -> Result<()>;
    }
}

#[tokio::test]
async fn test_intake_pipeline_e2e_lifecycle() -> Result<()> {
    let mut storage_mock = MockBlobStorageMock::new();
    let mut producer_mock = MockEventProducerMock::new();

    let transaction_csv_data = b"id,amount,currency,status\ntx_201,99.99,EUR,settled\ntx_202,450.00,USD,pending";
    let identity_json_data = b"{\"user_id\": \"usr_abc123\", \"action\": \"login_attempt\", \"risk_score\": 0.12}";
    let transaction_csv_size = i64::try_from(transaction_csv_data.len())?;
    let identity_json_size = i64::try_from(identity_json_data.len())?;

    // Mock representation of the new PipelineConfig payload structure loaded
    // from the config bucket.
    let pipeline_json_data = json!({
        "sources": [
            {
                "id": "financial-csv-source",
                "topic": "finance.gold.transactions",
                "schema_path": "schemas/transaction.avsc",
                "match_pattern": "^[^/]+/finance/.*\\.csv$",
                "parser": "csv"
            },
            {
                "id": "identity-json-source",
                "topic": "iam.gold.events",
                "schema_path": null,
                "match_pattern": "^[^/]+/identity/.*\\.json$",
                "parser": "json"
            }
        ]
    })
    .to_string();

    struct Catalog(String);
    #[async_trait]
    impl PipelineCatalog for Catalog {
        fn authorize_tenant(&self, tenant: &str) -> Result<()> {
            PipelineIdentity::new(tenant, "ingest", "revision_1").map(drop)
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            Ok(vec![PublishedPipeline {
                identity: PipelineIdentity::new(
                    tenant,
                    "ingest",
                    "revision_1",
                )?,
                definition: self.0.clone(),
            }])
        }
    }
    let catalog = Box::new(Catalog(pipeline_json_data));

    storage_mock
        .expect_object_metadata()
        .with(
            mockall::predicate::eq("galadril-bronze"),
            mockall::predicate::eq("tenant-alpha/finance/october_tx.csv"),
        )
        .times(1)
        .returning(|_, _| {
            Ok(ObjectMetadata {
                e_tag: "csv-etag".to_owned(),
                content_type: Some("text/csv".to_owned()),
                authorization: AuthzHints {
                    tenant: Some("tenant-alpha".to_string()),
                    viewers: vec!["finance-auditors".to_string()],
                    owner: Some("finance-manager".to_string()),
                    source_principal: Some("service:gateway".to_string()),
                    permission: Some("ingest".to_string()),
                    resource: Some(
                        "raw:tenant-alpha/finance/october_tx.csv".to_string(),
                    ),
                    authentication_provenance: Some(
                        "https://issuer.example".to_string(),
                    ),
                    delegation_id: Some("delegation-test".to_string()),
                    gol_admission: Some("gateway-admission".to_owned()),
                },
            })
        });

    storage_mock
        .expect_object_metadata()
        .with(
            mockall::predicate::eq("galadril-bronze"),
            mockall::predicate::eq("tenant-beta/identity/audit.json"),
        )
        .times(1)
        .returning(|_, _| {
            Ok(ObjectMetadata {
                e_tag: "json-etag".to_owned(),
                content_type: Some("application/json".to_owned()),
                authorization: AuthzHints {
                    tenant: Some("tenant-beta".to_string()),
                    viewers: vec!["security-ops".to_string()],
                    owner: Some("iam-admin".to_string()),
                    source_principal: Some("service:gateway".to_string()),
                    permission: Some("ingest".to_string()),
                    resource: Some(
                        "raw:tenant-beta/identity/audit.json".to_string(),
                    ),
                    authentication_provenance: Some(
                        "https://issuer.example".to_string(),
                    ),
                    delegation_id: Some("delegation-test".to_string()),
                    gol_admission: Some("gateway-admission".to_owned()),
                },
            })
        });

    storage_mock
        .expect_download_file()
        .with(
            mockall::predicate::eq("tenant-alpha/finance/october_tx.csv"),
            mockall::predicate::eq("csv-etag"),
        )
        .times(1)
        .return_once(move |_, _| Ok(Bytes::from_static(transaction_csv_data)));

    storage_mock
        .expect_download_file()
        .with(
            mockall::predicate::eq("tenant-beta/identity/audit.json"),
            mockall::predicate::eq("json-etag"),
        )
        .times(1)
        .return_once(move |_, _| Ok(Bytes::from_static(identity_json_data)));

    producer_mock
        .expect_publish()
        .withf(
            |topic: &str,
             schema: &Option<&str>,
             key: &str,
             payload: &Value,
             identity: &PipelineIdentity| {
                topic == "finance.gold.transactions" &&
                    *schema == Some("schemas/transaction.avsc") &&
                    !key.is_empty() &&
                    payload.get("id").and_then(Value::as_str) ==
                        Some("tx_201") &&
                    payload.pointer("/authz/gol_admission") ==
                        Some(&serde_json::json!("gateway-admission")) &&
                    payload.get("amount").and_then(Value::as_f64) ==
                        Some(99.99) &&
                    payload.get("currency").and_then(Value::as_str) ==
                        Some("EUR") &&
                    payload
                        .pointer("/observation/input_type")
                        .and_then(Value::as_str) ==
                        Some("TABULAR") &&
                    identity.tenant_id() == "tenant-alpha" &&
                    identity.pipeline_id() == "ingest" &&
                    identity.revision_id() == "revision_1"
            },
        )
        .times(1)
        .returning(|_, _, _, _, _| Ok(()));

    producer_mock
        .expect_publish()
        .withf(
            |topic: &str,
             schema: &Option<&str>,
             key: &str,
             payload: &Value,
             identity: &PipelineIdentity| {
                topic == "finance.gold.transactions" &&
                    *schema == Some("schemas/transaction.avsc") &&
                    !key.is_empty() &&
                    payload.get("id").and_then(Value::as_str) ==
                        Some("tx_202") &&
                    payload.get("amount").and_then(Value::as_f64) ==
                        Some(450.00) &&
                    payload.get("status").and_then(Value::as_str) ==
                        Some("pending") &&
                    identity.tenant_id() == "tenant-alpha"
            },
        )
        .times(1)
        .returning(|_, _, _, _, _| Ok(()));

    producer_mock
        .expect_publish()
        .withf(
            |topic: &str,
             schema: &Option<&str>,
             key: &str,
             payload: &Value,
             identity: &PipelineIdentity| {
                topic == "iam.gold.events" &&
                    schema.is_none() &&
                    !key.is_empty() &&
                    payload.get("user_id").and_then(Value::as_str) ==
                        Some("usr_abc123") &&
                    payload.get("action").and_then(Value::as_str) ==
                        Some("login_attempt") &&
                    payload.get("risk_score").and_then(Value::as_f64) ==
                        Some(0.12) &&
                    identity.tenant_id() == "tenant-beta"
            },
        )
        .times(1)
        .returning(|_, _, _, _, _| Ok(()));

    let router = PipelineRouter::new(catalog, 10_000);
    let ingestion_service = IngestionService::new(
        Box::new(storage_mock),
        Box::new(producer_mock),
        router,
    );

    // Multi-row CSV processing.
    let csv_pipeline_execution = ingestion_service
        .process(FileEvent {
            bucket: "galadril-bronze".to_string(),
            key: "tenant-alpha/finance/october_tx.csv".to_string(),
            size: transaction_csv_size,
            e_tag: "csv-etag".to_string(),
            content_type: "text/csv".to_string(),
            event_name: "s3:ObjectCreated:Put".to_string(),
            received_at: Utc::now(),
        })
        .await;

    assert!(
        csv_pipeline_execution.is_ok(),
        "The intake pipeline failed while handling structured multi-row CSV payloads: {:?}",
        csv_pipeline_execution.err()
    );

    // Single-document JSON parser route.
    let json_pipeline_execution = ingestion_service
        .process(FileEvent {
            bucket: "galadril-bronze".to_string(),
            key: "tenant-beta/identity/audit.json".to_string(),
            size: identity_json_size,
            e_tag: "json-etag".to_string(),
            content_type: "application/json".to_string(),
            event_name: "s3:ObjectCreated:Put".to_string(),
            received_at: Utc::now(),
        })
        .await;

    assert!(
        json_pipeline_execution.is_ok(),
        "The intake pipeline failed while processing native JSON telemetry frames: {:?}",
        json_pipeline_execution.err()
    );
    Ok(())
}

#[tokio::test]
async fn plugin_source_skips_authorized_non_trigger_before_publishing_match()
-> Result<()> {
    const ATTACHMENT: &str = "tenant-a/raw/device-events/diagnostic.bin";
    const TRIGGER: &str = "tenant-a/raw/device-events/reading.json";

    struct PublishedDeviceSource(String);
    #[async_trait]
    impl PipelineCatalog for PublishedDeviceSource {
        fn authorize_tenant(&self, tenant: &str) -> Result<()> {
            intake::domain::ports::validate_pipeline_tenant(tenant)
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            Ok(vec![PublishedPipeline {
                identity: PipelineIdentity::new(tenant, "device-data", "r7")?,
                definition: self.0.clone(),
            }])
        }
    }

    let release: SourceRelease = serde_json::from_value(json!({
        "artifact_sha256": "a".repeat(64),
        "schema_path":"signalprobe/1.0/reading.avsc",
        "parser":"json",
        "source_kind":"signalprobe",
        "avro_json": include_str!("fixtures/signalprobe_reading.avsc")
    }))?;
    let mut source = json!({
        "id":"readings",
        "topic":"example.device.readings",
        "match_pattern":"^tenant-a/raw/device-events/",
        "schema_path":release.schema_path(),
        "parser":release.parser(),
        "source_kind":release.source_kind(),
        "group_id":"device-events",
        "content_types":["application/json"],
        "capability_id":"signalprobe.input.events",
        "capability_version":"1.0.0"
    });
    release.compile_source(&mut source)?;
    let catalogue =
        PublishedDeviceSource(json!({"sources":[source]}).to_string());

    let mut storage = MockBlobStorageMock::new();
    storage
        .expect_object_metadata()
        .times(4)
        .returning(|_, key| {
            let content_type = match key {
                ATTACHMENT => Some("application/octet-stream".to_owned()),
                TRIGGER => Some("application/json".to_owned()),
                _ => None,
            };
            Ok(ObjectMetadata {
                e_tag: "\"immutable-device-object\"".to_owned(),
                content_type,
                authorization: AuthzHints {
                    tenant: Some("tenant-a".to_owned()),
                    viewers: Vec::new(),
                    owner: Some("device-operator".to_owned()),
                    source_principal: Some("service:gateway".to_owned()),
                    permission: Some("ingest".to_owned()),
                    resource: Some(format!("raw:{key}")),
                    authentication_provenance: Some(
                        "https://issuer.example".to_owned(),
                    ),
                    delegation_id: Some("device-source-delegation".to_owned()),
                    gol_admission: Some("device-source-admission".to_owned()),
                },
            })
        });
    storage
        .expect_download_file()
        .with(
            mockall::predicate::eq(TRIGGER),
            mockall::predicate::eq("\"immutable-device-object\""),
        )
        .times(1)
        .returning(|_, _| {
            Ok(Bytes::from_static(
                br#"{"count":18,"source":"supplied-by-upload","storage_path":"supplied-by-upload"}"#,
            ))
        });

    let mut producer = MockEventProducerMock::new();
    producer
        .expect_publish_versioned()
        .withf(move |topic, schema, _, payload, identity| {
            topic == "example.device.readings" &&
                schema.identity() == release.source_schema() &&
                payload.get("count") == Some(&json!(18)) &&
                payload.get("source") == Some(&json!("readings")) &&
                payload.get("storage_path") ==
                    Some(&json!(format!(
                        "s3://galadril-bronze/{TRIGGER}"
                    ))) &&
                payload.pointer("/observation/source/source_kind") ==
                    Some(&json!("signalprobe")) &&
                payload.pointer("/authz/gol_admission") ==
                    Some(&json!("device-source-admission")) &&
                identity.execution_identity() == "tenant-a/device-data/r7"
        })
        .times(1)
        .returning(|_, _, _, _, _| Ok(()));
    let service = IngestionService::new(
        Box::new(storage),
        Box::new(producer),
        PipelineRouter::new(Box::new(catalogue), 10),
    );
    let event = |key: &str, media: &str| FileEvent {
        bucket: "galadril-bronze".to_owned(),
        key: key.to_owned(),
        size: 14,
        e_tag: "immutable-device-object".to_owned(),
        content_type: media.to_owned(),
        event_name: "s3:ObjectCreated:Put".to_owned(),
        received_at: Utc::now(),
    };

    service
        .process(event(ATTACHMENT, "application/json"))
        .await?;
    let mut stale = event(TRIGGER, "application/json");
    stale.e_tag = "older-storage-version".to_owned();
    assert!(service.process(stale).await.is_err());
    assert!(
        service
            .process(event(
                "tenant-a/raw/device-events/unknown.json",
                "application/json"
            ))
            .await
            .is_err()
    );
    service.process(event(TRIGGER, "")).await?;
    Ok(())
}
