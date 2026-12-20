//! Integration testing suite for the `intake` processing pipeline.

use anyhow::Result;
use async_trait::async_trait;
use bytes::Bytes;
use chrono::Utc;
use galadril_registry::source_release::SourceRelease;
use intake::application::IngestionService;
use intake::application::router::PipelineRouter;
use intake::domain::models::FileEvent;
use intake::domain::permits::{
    DeliveryPermit, IngestionPermit, PermitPhase, PermitRequest,
};
use intake::domain::ports::{
    AuthzHints, BlobStorage, EventProducer, IngestionServicePort,
    ObjectMetadata, PipelineCatalog, PipelineIdentity, PublishedAvro,
    PublishedPipeline, RetiredObject,
};
use mockall::mock;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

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
        async fn encode(&self, topic: &str, schema_path: Option<&str>, key: &str, payload: &Value, identity: &PipelineIdentity) -> Result<Vec<u8>>;
        async fn encode_versioned(&self, topic: &str, schema: &PublishedAvro, key: &str, payload: &Value, identity: &PipelineIdentity) -> Result<Vec<u8>>;
        async fn deliver(&self, topic:&str, key:&str, bytes:&[u8], identity:&PipelineIdentity)->Result<()>;
    }
}

const READING:&[u8]=br#"{"count":18,"source":"supplied-by-upload","storage_path":"supplied-by-upload"}"#;

struct Permits;

#[async_trait]
impl IngestionPermit for Permits {
    async fn authorize(
        &self,
        request: &PermitRequest<'_>,
    ) -> Result<Option<DeliveryPermit>> {
        let (pipeline, revision, source) = match request.tenant {
            "tenant-alpha" => ("ingest", "revision_1", "financial-csv-source"),
            "tenant-beta" => ("ingest", "revision_1", "identity-json-source"),
            "tenant-a"
                if std::path::Path::new(request.object_key)
                    .extension()
                    .is_some_and(|ext| ext.eq_ignore_ascii_case("bin")) =>
            {
                return Ok(None);
            },
            "tenant-a" => ("device-data", "r7", "readings"),
            _ => anyhow::bail!("unexpected tenant"),
        };
        Ok(Some(DeliveryPermit {
            pipeline_id: pipeline.into(),
            revision_id: revision.into(),
            source_id: source.into(),
            gol_admission: request.gol_admission.into(),
        }))
    }
}

fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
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
        .returning(move |_, _| {
            Ok(ObjectMetadata {
                sha256: sha(transaction_csv_data),
                size: transaction_csv_size,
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
        .returning(move |_, _| {
            Ok(ObjectMetadata {
                sha256: sha(identity_json_data),
                size: identity_json_size,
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
        .expect_encode()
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
        .returning(|_, _, _, _, _| Ok(vec![1]));

    producer_mock
        .expect_encode()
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
        .returning(|_, _, _, _, _| Ok(vec![1]));

    producer_mock
        .expect_encode()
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
        .returning(|_, _, _, _, _| Ok(vec![1]));

    producer_mock
        .expect_deliver()
        .times(3)
        .withf(|_, key, data, _| !key.is_empty() && data == [1])
        .returning(|_, _, _, _| Ok(()));
    let router = PipelineRouter::new(catalog, 10_000);
    let ingestion_service = IngestionService::new(
        Box::new(storage_mock),
        Box::new(producer_mock),
        router,
        Box::new(Permits),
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
    const REMOVED: &str = "tenant-a/raw/device-events/retired.json";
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
        .with(
            mockall::predicate::eq("galadril-bronze"),
            mockall::predicate::eq(REMOVED),
        )
        .times(1)
        .returning(|_, _| Err(RetiredObject.into()));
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
                sha256: sha(READING),
                size: i64::try_from(READING.len())?,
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
        .expect_encode_versioned()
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
        .returning(|_, _, _, _, _| Ok(vec![1]));
    producer
        .expect_deliver()
        .times(1)
        .withf(|topic, key, data, identity| {
            topic == "example.device.readings" &&
                !key.is_empty() &&
                data == [1] &&
                identity.execution_identity() == "tenant-a/device-data/r7"
        })
        .returning(|_, _, _, _| Ok(()));
    let service = IngestionService::new(
        Box::new(storage),
        Box::new(producer),
        PipelineRouter::new(Box::new(catalogue), 10),
        Box::new(Permits),
    );
    let event = |key: &str, media: &str| FileEvent {
        bucket: "galadril-bronze".to_owned(),
        key: key.to_owned(),
        size: i64::try_from(READING.len()).unwrap_or_default(),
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
    // A copy event can outlive an expired promotion. No download or
    // publication may occur for it, but the next offset must still run.
    service.process(event(REMOVED, "")).await?;
    service.process(event(TRIGGER, "")).await?;
    Ok(())
}

#[tokio::test]
async fn denial_tampering_and_retired_pins_prevent_every_kafka_effect()
-> Result<()> {
    #[derive(Clone, Copy, PartialEq, Eq)]
    enum Failure {
        Retired,
        Denied,
        Digest,
        Revoked,
        Replaced,
        Unavailable,
        Sensor,
        Schema,
        Registry,
        Oversized,
        Acknowledge,
    }
    struct Gate(Failure, std::sync::Arc<std::sync::atomic::AtomicBool>);
    #[async_trait]
    impl IngestionPermit for Gate {
        async fn authorize(
            &self,
            request: &PermitRequest<'_>,
        ) -> Result<Option<DeliveryPermit>> {
            assert_eq!(request.gol_admission, "original");
            match (self.0, request.phase) {
                (Failure::Denied, PermitPhase::Read) |
                (Failure::Revoked, PermitPhase::Publish) => return Ok(None),
                (Failure::Unavailable, _) => {
                    anyhow::bail!("gateway unavailable")
                },
                (_, PermitPhase::Rejected) => {
                    self.1.store(true, std::sync::atomic::Ordering::Release);
                    if self.0 == Failure::Acknowledge {
                        anyhow::bail!("receipt unavailable")
                    }
                    return Ok(None);
                },
                (_, PermitPhase::Published) => {
                    anyhow::bail!("unexpected completion")
                },
                _ => {},
            }
            Ok(Some(DeliveryPermit {
                pipeline_id: "pipeline".into(),
                revision_id: if self.0 == Failure::Retired ||
                    (self.0 == Failure::Replaced &&
                        request.phase == PermitPhase::Publish)
                {
                    "previous"
                } else {
                    "current"
                }
                .into(),
                source_id: "input".into(),
                gol_admission: "renewed".into(),
            }))
        }
    }
    struct Sources(&'static str);
    #[async_trait]
    impl PipelineCatalog for Sources {
        fn authorize_tenant(&self, tenant: &str) -> Result<()> {
            assert_eq!(tenant, "a");
            Ok(())
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            Ok(vec![PublishedPipeline{
                identity:PipelineIdentity::new(tenant,"pipeline","current")?,
                definition:json!({"sources":[{"id":"input","parser":self.0,"topic":"raw","match_pattern":"^a/raw/"}]}).to_string()
            }])
        }
    }
    for failure in [
        Failure::Retired,
        Failure::Denied,
        Failure::Digest,
        Failure::Revoked,
        Failure::Replaced,
        Failure::Unavailable,
        Failure::Sensor,
        Failure::Schema,
        Failure::Registry,
        Failure::Oversized,
        Failure::Acknowledge,
    ] {
        let (parser, bytes, mime): (&str, &'static [u8], &str) = match failure
        {
            Failure::Sensor | Failure::Acknowledge => {
                ("sensor_json", b"{}", "application/json")
            },
            Failure::Schema | Failure::Registry | Failure::Oversized => {
                ("json", b"[{},{}]", "application/json")
            },
            _ => ("text", b"file", "text/plain"),
        };
        let size = i64::try_from(bytes.len())?;
        let rejected =
            std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let mut storage = MockBlobStorageMock::new();
        storage
            .expect_object_metadata()
            .times(1)
            .returning(move |_, key| {
                Ok(ObjectMetadata {
                    sha256: sha(bytes),
                    size,
                    e_tag: "etag".into(),
                    content_type: Some(mime.into()),
                    authorization: AuthzHints {
                        tenant: Some("a".into()),
                        owner: Some("user".into()),
                        viewers: vec![],
                        source_principal: Some("service:gateway".into()),
                        permission: Some("ingest".into()),
                        resource: Some(format!("raw:{key}")),
                        authentication_provenance: Some("issuer".into()),
                        delegation_id: Some("delegation".into()),
                        gol_admission: Some("original".into()),
                    },
                })
            });
        if matches!(
            failure,
            Failure::Digest |
                Failure::Revoked |
                Failure::Replaced |
                Failure::Sensor |
                Failure::Schema |
                Failure::Registry |
                Failure::Oversized |
                Failure::Acknowledge
        ) {
            storage
                .expect_download_file()
                .times(1)
                .returning(move |_, _| {
                    Ok(Bytes::from_static(if failure == Failure::Digest {
                        b"fake"
                    } else {
                        bytes
                    }))
                });
        }
        let mut producer = MockEventProducerMock::new();
        if matches!(
            failure,
            Failure::Revoked |
                Failure::Replaced |
                Failure::Registry |
                Failure::Oversized |
                Failure::Schema
        ) {
            producer
                .expect_encode()
                .times(1)
                .return_once(|_, _, _, _, _| Ok(vec![1]));
        }
        if matches!(
            failure,
            Failure::Registry | Failure::Oversized | Failure::Schema
        ) {
            producer.expect_encode().times(1).return_once(
                move |_, _, _, _, _| match failure {
                    Failure::Registry => anyhow::bail!("registry offline"),
                    Failure::Oversized => Ok(vec![0; 1024 * 1024]),
                    _ => Err(intake::domain::ports::InvalidRecord.into()),
                },
            );
        }
        let service = IngestionService::new(
            Box::new(storage),
            Box::new(producer),
            PipelineRouter::new(Box::new(Sources(parser)), 2),
            Box::new(Gate(failure, std::sync::Arc::clone(&rejected))),
        );
        let result = service
            .process(FileEvent {
                key: "a/raw/group/file.txt".into(),
                bucket: "raw".into(),
                size,
                e_tag: "etag".into(),
                content_type: mime.into(),
                event_name: "s3:ObjectCreated:Copy".into(),
                received_at: Utc::now(),
            })
            .await;
        assert_eq!(
            rejected.load(std::sync::atomic::Ordering::Acquire),
            matches!(
                failure,
                Failure::Sensor |
                    Failure::Schema |
                    Failure::Oversized |
                    Failure::Acknowledge
            )
        );
        assert_eq!(
            result.is_ok(),
            matches!(
                failure,
                Failure::Denied |
                    Failure::Revoked |
                    Failure::Sensor |
                    Failure::Schema |
                    Failure::Oversized
            )
        );
    }
    Ok(())
}
