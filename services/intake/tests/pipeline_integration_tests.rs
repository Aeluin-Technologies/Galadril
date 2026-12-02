//! Integration testing suite for the `intake` processing pipeline.

use anyhow::Result;
use async_trait::async_trait;
use bytes::Bytes;
use chrono::Utc;
use intake::application::IngestionService;
use intake::application::router::PipelineRouter;
use intake::domain::models::FileEvent;
use intake::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, IngestionServicePort,
    PipelineCatalog, PipelineIdentity, PublishedPipeline,
};
use mockall::mock;
use serde_json::{Value, json};

mock! {
    /// Mock implementation of the BlobStorage port matching exact trait declaration bounds.
    pub BlobStorageMock {}

    #[async_trait]
    impl BlobStorage for BlobStorageMock {
        async fn download_file(&self, key: &str) -> Result<Bytes>;
        async fn authz_hints(&self, bucket: &str, key: &str) -> Result<AuthzHints>;
    }
}

mock! {
    /// Mock implementation of the EventProducer port matching exact trait declaration bounds.
    pub EventProducerMock {}

    #[async_trait]
    impl EventProducer for EventProducerMock {
        #[mockall::concretize]
        async fn publish(&self, topic: &str, schema_path: Option<&str>, key: &str, payload: &Value, identity: &PipelineIdentity) -> Result<()>;
    }
}

#[tokio::test]
async fn test_intake_pipeline_e2e_lifecycle() {
    let mut storage_mock = MockBlobStorageMock::new();
    let mut producer_mock = MockEventProducerMock::new();

    let transaction_csv_data = b"id,amount,currency,status\ntx_201,99.99,EUR,settled\ntx_202,450.00,USD,pending";
    let identity_json_data = b"{\"user_id\": \"usr_abc123\", \"action\": \"login_attempt\", \"risk_score\": 0.12}";
    let transaction_csv_size = transaction_csv_data.len() as i64;
    let identity_json_size = identity_json_data.len() as i64;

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
        .expect_authz_hints()
        .with(
            mockall::predicate::eq("galadril-bronze"),
            mockall::predicate::eq("tenant-alpha/finance/october_tx.csv"),
        )
        .times(1)
        .returning(|_, _| {
            Ok(AuthzHints {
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
            })
        });

    storage_mock
        .expect_authz_hints()
        .with(
            mockall::predicate::eq("galadril-bronze"),
            mockall::predicate::eq("tenant-beta/identity/audit.json"),
        )
        .times(1)
        .returning(|_, _| {
            Ok(AuthzHints {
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
            })
        });

    storage_mock
        .expect_download_file()
        .with(mockall::predicate::eq(
            "tenant-alpha/finance/october_tx.csv",
        ))
        .times(1)
        .return_once(move |_| Ok(Bytes::from_static(transaction_csv_data)));

    storage_mock
        .expect_download_file()
        .with(mockall::predicate::eq("tenant-beta/identity/audit.json"))
        .times(1)
        .return_once(move |_| Ok(Bytes::from_static(identity_json_data)));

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
}
