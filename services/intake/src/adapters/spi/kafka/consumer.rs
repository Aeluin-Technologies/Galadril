//! Kafka consumer for incoming bucket event handling.

use std::time::{Duration, Instant};

use anyhow::{Context, Result, anyhow};
use chrono::Utc;
use galadril_registry::adapters::lakefs::is_scope_marker;
use opentelemetry::metrics::{Counter, Histogram};
use opentelemetry::propagation::Extractor;
use opentelemetry::{Context as OtelContext, KeyValue, global};
use rdkafka::config::ClientConfig;
use rdkafka::consumer::{CommitMode, Consumer, StreamConsumer};
use rdkafka::message::{Headers, Message};
use serde::Deserialize;
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;

use crate::domain::models::FileEvent;
use crate::domain::ports::IngestionServicePort;

/// MinIO/S3 notification.
///
/// [Reference](https://min.io/docs/minio/linux/administration/monitoring/bucket-notifications.html)
#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
struct S3EventNotification {
    /// Array of cloud events.
    records: Vec<S3EventRecord>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct S3EventRecord {
    /// Event verb.
    event_name: String,
    /// Object-store event timestamp retained across Kafka replay.
    #[serde(default)]
    event_time: Option<chrono::DateTime<Utc>>,
    /// Nested target entity.
    s3: S3Entity,
}

#[derive(Debug, Deserialize)]
struct S3Entity {
    bucket: S3Bucket,
    object: S3Object,
}

#[derive(Debug, Deserialize)]
struct S3Bucket {
    name: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct S3Object {
    /// Storage key path.
    key: String,
    #[serde(default)]
    size: Option<i64>,
    #[serde(default)]
    e_tag: String,
    #[serde(default)]
    content_type: String,
}

/// Consumer adapter executing tasks on brokers payloads.
pub struct KafkaConsumerAdapter<'service> {
    consumer: StreamConsumer,
    metrics: ConsumerMetrics,
    service: &'service dyn IngestionServicePort,
}

struct ConsumerMetrics {
    messages: Counter<u64>,
    duration: Histogram<f64>,
}

impl ConsumerMetrics {
    fn new() -> Self {
        let meter = global::meter("galadril.intake.kafka");
        Self {
            messages: meter
                .u64_counter("messaging.process.count")
                .with_description("number of processed kafka messages")
                .build(),
            duration: meter
                .f64_histogram("messaging.process.duration")
                .with_description("kafka message processing duration")
                .with_unit("s")
                .build(),
        }
    }

    #[inline]
    fn record(&self, started_at: Instant, succeeded: bool) {
        let attributes = [KeyValue::new(
            "messaging.process.status",
            if succeeded { "success" } else { "error" },
        )];
        self.messages.add(1, &attributes);
        self.duration
            .record(started_at.elapsed().as_secs_f64(), &attributes);
    }
}

struct KafkaHeaderExtractor<'a, H: Headers>(&'a H);

impl<H: Headers> Extractor for KafkaHeaderExtractor<'_, H> {
    fn get(&self, key: &str) -> Option<&str> {
        self.0.iter().find_map(|header| {
            if !header.key.eq_ignore_ascii_case(key) {
                return None;
            }
            header
                .value
                .and_then(|value| std::str::from_utf8(value).ok())
        })
    }

    fn keys(&self) -> Vec<&str> {
        self.0.iter().map(|header| header.key).collect()
    }
}

fn parent_context<H: Headers>(headers: Option<&H>) -> OtelContext {
    headers.map_or_else(OtelContext::new, |headers| {
        global::get_text_map_propagator(|propagator| {
            propagator.extract(&KafkaHeaderExtractor(headers))
        })
    })
}

impl<'service> KafkaConsumerAdapter<'service> {
    /// Connects and registers consumer groups against a target topic.
    ///
    /// # Errors
    ///
    /// Returns an error if the topic cannot be ensured or the consumer cannot
    /// be created or subscribed.
    pub async fn new(
        brokers: &str,
        group_id: &str,
        topic: &str,
        service: &'service dyn IngestionServicePort,
    ) -> Result<Self> {
        let mut config = ClientConfig::new();
        config
            .set("bootstrap.servers", brokers)
            .set("group.id", group_id)
            .set("auto.offset.reset", "earliest")
            .set("enable.auto.commit", "false");

        super::ensure_topic(&config, topic).await?;

        let consumer: StreamConsumer = config.create()?;
        consumer.subscribe(&[topic])?;

        tracing::info!(
            event.name = "kafka.consumer.ready",
            ?brokers,
            ?group_id,
            ?topic,
            "kafka consumer ready"
        );

        Ok(Self {
            consumer,
            metrics: ConsumerMetrics::new(),
            service,
        })
    }

    /// Processes notifications in broker order and commits each completed
    /// offset.
    ///
    /// # Errors
    /// Stops on a processing or commit failure so the next process can replay
    /// from the last committed offset. A later offset must never skip failed
    /// work.
    pub async fn run(&self) -> Result<()> {
        tracing::info!(
            event.name = "kafka.consumer.listening",
            "listening to kafka events"
        );

        loop {
            let message = match self.consumer.recv().await {
                Ok(message) => message,
                Err(error) => {
                    tracing::error!(
                        event.name = "kafka.consumer.failed",
                        error = %error,
                        "kafka receive failed"
                    );
                    tokio::time::sleep(Duration::from_secs(1)).await;
                    continue;
                },
            };

            if let Some(payload) = message.payload() {
                let span = tracing::info_span!(
                    "kafka.message.process",
                    otel.kind = "consumer",
                    messaging.system = "kafka",
                    messaging.destination.name = %message.topic(),
                    messaging.kafka.offset = message.offset(),
                );
                if let Err(error) =
                    span.set_parent(parent_context(message.headers()))
                {
                    tracing::warn!(
                        event.name = "trace.parent.rejected",
                        error = %error,
                        "incoming kafka trace parent rejected"
                    );
                }

                let started_at = Instant::now();
                let result =
                    self.handle_message(payload).instrument(span).await;
                self.metrics.record(started_at, result.is_ok());
                if let Err(error) = result {
                    tracing::error!(
                        event.name = "kafka.message.failed",
                        partition = message.partition(),
                        offset = message.offset(),
                        "notification failed before offset commit"
                    );
                    return Err(error)
                        .context("Failed to process Kafka notification");
                }
            }

            if let Err(error) =
                self.consumer.commit_message(&message, CommitMode::Sync)
            {
                tracing::error!(
                    event.name = "kafka.offset.commit.failed",
                    partition = message.partition(),
                    offset = message.offset(),
                    "failed to confirm processed message offset"
                );
                return Err(error)
                    .context("Failed to commit Kafka notification");
            }
        }
    }

    async fn handle_message(&self, payload: &[u8]) -> Result<()> {
        let notification: S3EventNotification =
            serde_json::from_slice(payload)
                .context("Failed to deserialize S3 event notification")?;

        let mut errors = Vec::new();

        for record in notification.records {
            if !record.event_name.starts_with("s3:ObjectCreated") {
                continue;
            }

            let bucket = record.s3.bucket.name;
            let key = urlencoding::decode(&record.s3.object.key)
                .map(|decoded| decoded.into_owned())
                .unwrap_or_else(|_| record.s3.object.key.clone());

            // The shared bucket also emits control-plane writes that cannot
            // carry an ingestion delegation.
            if is_scope_marker(&key) ||
                key.split('/').any(|part| part == "_lakefs")
            {
                tracing::debug!(
                    event.name = "storage.internal_notification.skipped"
                );
                continue;
            }

            let path_buf = std::path::Path::new(&key);
            if path_buf.components().any(|c| {
                matches!(
                    c,
                    std::path::Component::ParentDir |
                        std::path::Component::RootDir
                )
            }) {
                errors.push(anyhow!(
                    "Path traversal attempt detected in key: {key}"
                ));
                continue;
            }

            tracing::info!(
                event.name = "storage.object.detected",
                %bucket,
                %key,
                "new object detected from notification"
            );
            let event = FileEvent {
                bucket,
                key,
                size: record.s3.object.size.unwrap_or(0),
                e_tag: record.s3.object.e_tag,
                content_type: record.s3.object.content_type,
                event_name: record.event_name,
                received_at: record.event_time.unwrap_or_else(Utc::now),
            };
            if let Err(err) = self.service.process(event).await {
                errors.push(err);
            }
        }

        if !errors.is_empty() {
            return Err(anyhow!("Batch processing failures: {errors:?}"));
        }

        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use async_trait::async_trait;
    use opentelemetry::trace::TraceContextExt as _;
    use opentelemetry_sdk::propagation::TraceContextPropagator;
    use rdkafka::message::{Header, OwnedHeaders};

    use super::*;

    #[test]
    fn kafka_headers_preserve_w3c_remote_parent() {
        global::set_text_map_propagator(TraceContextPropagator::new());
        let value = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
        let headers = OwnedHeaders::new().insert(Header {
            key: "traceparent",
            value: Some(value),
        });

        let context = parent_context(Some(&headers));
        let span = context.span();

        assert!(span.span_context().is_remote());
        assert_eq!(
            span.span_context().trace_id().to_string(),
            "4bf92f3577b34da6a3ce929d0e0e4736"
        );
    }

    struct MockIngestionService {
        processed: Mutex<Vec<FileEvent>>,
        should_fail: bool,
    }

    #[async_trait]
    impl IngestionServicePort for MockIngestionService {
        async fn process(&self, event: FileEvent) -> Result<()> {
            if self.should_fail {
                return Err(anyhow!("Database timeout"));
            }
            self.processed
                .lock()
                .map_err(|_| anyhow!("test ingestion lock poisoned"))?
                .push(event);
            Ok(())
        }
    }

    fn create_test_adapter(
        service: &dyn IngestionServicePort,
    ) -> Result<KafkaConsumerAdapter<'_>> {
        let config = ClientConfig::new()
            .set("bootstrap.servers", "localhost:9092")
            .set("group.id", "test-group")
            .clone();
        let consumer: StreamConsumer = config.create()?;
        Ok(KafkaConsumerAdapter {
            consumer,
            metrics: ConsumerMetrics::new(),
            service,
        })
    }

    #[tokio::test]
    async fn failed_notification_replays_before_later_offsets_commit()
    -> Result<()> {
        use std::sync::atomic::{AtomicBool, Ordering};

        use rdkafka::consumer::BaseConsumer;
        use rdkafka::mocking::MockCluster;
        use rdkafka::producer::{FutureProducer, FutureRecord};
        use rdkafka::{Offset, TopicPartitionList};

        struct Recovery {
            available: AtomicBool,
            resumed: MockIngestionService,
        }

        #[async_trait]
        impl IngestionServicePort for Recovery {
            async fn process(&self, event: FileEvent) -> Result<()> {
                if self.available.load(Ordering::Acquire) {
                    return self.resumed.process(event).await;
                }
                anyhow::ensure!(
                    !event.key.ends_with("/poison.txt"),
                    "Object must be retried"
                );
                Ok(())
            }
        }

        const TOPIC: &str = "raw-notifications";
        const BROKER_TIMEOUT: Duration = Duration::from_secs(3);

        let cluster = MockCluster::new(1)?;
        cluster.create_topic(TOPIC, 1, 1)?;
        let mut config = ClientConfig::new();
        config.set("bootstrap.servers", cluster.bootstrap_servers());
        let producer: FutureProducer = config.create()?;
        config
            .set("group.id", "intake-failure-regression")
            .set("enable.auto.commit", "false")
            .set("auto.offset.reset", "earliest");
        for name in ["before.txt", "poison.txt", "poison.txt", "after.txt"] {
            let key = format!("tenant/raw/default/{name}");
            let body = serde_json::to_vec(&serde_json::json!({"Records": [{
                "eventName": "s3:ObjectCreated:Copy",
                "s3": {"bucket": {"name": "lake"}, "object": {"key": key, "eTag": "stable-etag"}},
            }]}))?;
            producer
                .send(
                    FutureRecord::to(TOPIC).key(&key).payload(&body),
                    BROKER_TIMEOUT,
                )
                .await
                .map_err(|(error, _)| error)?;
        }

        let inspector: BaseConsumer = config.create()?;
        let committed_offset = || -> Result<Offset> {
            let mut query = TopicPartitionList::new();
            query.add_partition(TOPIC, 0);
            let offsets =
                inspector.committed_offsets(query, BROKER_TIMEOUT)?;
            let partition = offsets.find_partition(TOPIC, 0).context(
                "The source partition is missing from the offset response",
            )?;
            partition.error()?;
            Ok(partition.offset())
        };
        let service = Recovery {
            available: AtomicBool::new(false),
            resumed: MockIngestionService {
                processed: Mutex::new(Vec::new()),
                should_fail: false,
            },
        };
        let consumer: StreamConsumer = config.create()?;
        consumer.subscribe(&[TOPIC])?;
        let adapter = KafkaConsumerAdapter {
            consumer,
            metrics: ConsumerMetrics::new(),
            service: &service,
        };
        let outcome =
            tokio::time::timeout(Duration::from_secs(12), adapter.run())
                .await
                .context(
                    "The broker did not deliver the failing notification",
                )?;
        assert!(outcome.is_err(), "The invalid object must stop consumption");
        let checkpoint = committed_offset()?;
        assert_eq!(checkpoint, Offset::Offset(1));

        // Seek to the persisted offset while retaining MockCluster membership.
        service.available.store(true, Ordering::Release);
        adapter
            .consumer
            .seek(TOPIC, 0, checkpoint, BROKER_TIMEOUT)?;
        let acknowledged = async {
            loop {
                if committed_offset()? == Offset::Offset(4) {
                    return Ok::<(), anyhow::Error>(());
                }
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
        };
        tokio::select! {
            outcome = adapter.run() => outcome?,
            outcome = tokio::time::timeout(Duration::from_secs(12), acknowledged) => {
                outcome.context("The recovered consumer did not acknowledge the replay")??;
            },
        }

        let processed = service
            .resumed
            .processed
            .lock()
            .map_err(|_| anyhow!("test ingestion lock poisoned"))?;
        let [first, duplicate, last] = processed.as_slice() else {
            anyhow::bail!(
                "Expected the failed object, its duplicate and the next object"
            );
        };
        assert!(first.key.ends_with("/poison.txt"));
        assert!(last.key.ends_with("/after.txt"));
        assert_eq!(
            crate::application::layers::observation_ids(first),
            crate::application::layers::observation_ids(duplicate),
        );
        Ok(())
    }

    #[tokio::test]
    async fn internal_storage_notifications_do_not_enter_ingestion()
    -> Result<()> {
        let service = MockIngestionService {
            processed: Mutex::new(Vec::new()),
            should_fail: true,
        };
        let adapter = create_test_adapter(&service)?;
        let payload = br#"{
            "Records": [
                {"eventName":"s3:ObjectCreated:Put","s3":{"bucket":{"name":"lake"},"object":{"key":"tenant%2F_lakefs%2Fdummy"}}},
                {"eventName":"s3:ObjectCreated:Put","s3":{"bucket":{"name":"lake"},"object":{"key":".platform-models%2F_registry%2Ftenant.json"}}},
                {"eventName":"s3:ObjectCreated:Put","s3":{"bucket":{"name":"lake"},"object":{"key":"tenant%2F_registry%2Ftenant.json"}}}
            ]
        }"#;
        adapter.handle_message(payload).await?;
        for key in [
            ".other/_registry/tenant.json",
            ".platform-models/_registry/tenant.json.bak",
            "tenant/raw/_registry/tenant.json",
        ] {
            let event = serde_json::json!({"Records": [{
                "eventName": "s3:ObjectCreated:Put",
                "s3": {"bucket": {"name": "lake"}, "object": {"key": key}}
            }]});
            assert!(
                adapter
                    .handle_message(&serde_json::to_vec(&event)?)
                    .await
                    .is_err()
            );
        }
        assert!(
            service
                .processed
                .lock()
                .map_err(|_| anyhow!("test lock poisoned"))?
                .is_empty()
        );
        Ok(())
    }

    #[tokio::test]
    async fn test_handle_message_success() -> Result<()> {
        let service = MockIngestionService {
            processed: Mutex::new(vec![]),
            should_fail: false,
        };
        let adapter = create_test_adapter(&service)?;

        let payload = r#"{
            "Records": [
                {
                    "eventName": "s3:ObjectCreated:Put",
                    "eventTime": "2026-08-18T12:34:56Z",
                    "s3": {
                        "bucket": { "name": "production-bucket" },
                        "object": { "key": "uploads%2Fdata.csv", "eTag": "abc", "contentType": "text/csv" }
                    }
                }
            ]
        }"#.as_bytes();

        adapter.handle_message(payload).await?;

        let processed = service
            .processed
            .lock()
            .map_err(|_| anyhow!("test ingestion lock poisoned"))?;
        let [event] = processed.as_slice() else {
            anyhow::bail!("Expected one ingested notification");
        };
        assert_eq!(event.bucket, "production-bucket");
        assert_eq!(event.key, "uploads/data.csv");
        assert_eq!(event.e_tag, "abc");
        assert_eq!(event.content_type, "text/csv");
        assert_eq!(
            event.received_at.to_rfc3339(),
            "2026-08-18T12:34:56+00:00"
        );
        Ok(())
    }

    #[tokio::test]
    async fn test_handle_message_skips_non_creation_events() -> Result<()> {
        let service = MockIngestionService {
            processed: Mutex::new(vec![]),
            should_fail: false,
        };
        let adapter = create_test_adapter(&service)?;

        let payload = r#"{
            "Records": [
                {
                    "eventName": "s3:ObjectRemoved:Delete",
                    "s3": {
                        "bucket": { "name": "production-bucket" },
                        "object": { "key": "uploads%2Fdata.csv", "eTag": "abc", "contentType": "text/csv" }
                    }
                }
            ]
        }"#.as_bytes();

        let result = adapter.handle_message(payload).await;
        assert!(result.is_ok());

        let processed = service.processed.lock();
        assert!(processed.is_ok());
        if let Ok(processed) = processed {
            assert!(processed.is_empty());
        }
        Ok(())
    }

    #[tokio::test]
    async fn test_handle_message_path_traversal_protection() -> Result<()> {
        let service = MockIngestionService {
            processed: Mutex::new(vec![]),
            should_fail: false,
        };
        let adapter = create_test_adapter(&service)?;

        let payload = r#"{
            "Records": [
                {
                    "eventName": "s3:ObjectCreated:Put",
                    "s3": {
                        "bucket": { "name": "production-bucket" },
                        "object": { "key": "..%2F..%2F..%2Fetc%2Fpasswd", "eTag": "abc", "contentType": "text/plain" }
                    }
                }
            ]
        }"#.as_bytes();

        let result = adapter.handle_message(payload).await;
        assert!(result.is_err());

        let processed = service.processed.lock();
        assert!(processed.is_ok());
        if let Ok(processed) = processed {
            assert!(processed.is_empty());
        }
        Ok(())
    }

    #[tokio::test]
    async fn test_handle_message_batch_fault_isolation() -> Result<()> {
        let service = MockIngestionService {
            processed: Mutex::new(vec![]),
            should_fail: true,
        };
        let adapter = create_test_adapter(&service)?;

        let payload = r#"{
            "Records": [
                {
                    "eventName": "s3:ObjectCreated:Put",
                    "s3": {
                        "bucket": { "name": "bucket-1" },
                        "object": { "key": "file1.json", "eTag": "1", "contentType": "application/json" }
                    }
                },
                {
                    "eventName": "s3:ObjectCreated:Put",
                    "s3": {
                        "bucket": { "name": "bucket-1" },
                        "object": { "key": "file2.json", "eTag": "2", "contentType": "application/json" }
                    }
                }
            ]
        }"#.as_bytes();

        let result = adapter.handle_message(payload).await;
        assert!(result.is_err());
        let Some(error) = result.err() else {
            return Err(anyhow!("expected batch processing to fail"));
        };
        assert!(format!("{error:?}").contains("Database timeout"));
        Ok(())
    }
}

#[cfg(test)]
#[path = "consumer_mail_tests.rs"]
mod mail_tests;
