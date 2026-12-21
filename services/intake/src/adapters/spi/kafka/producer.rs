//! Kafka producer with dynamic schema resolution and Avro encoding.

use std::path::PathBuf;
use std::time::Duration;

use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use rdkafka::config::ClientConfig;
use rdkafka::message::{Header, OwnedHeaders};
use rdkafka::producer::{FutureProducer, FutureRecord};

use super::SchemaCodec;
use crate::domain::ports::{EventProducer, PipelineIdentity, PublishedAvro};
use crate::telemetry::current_w3c_carrier;

#[cfg(test)]
#[path = "producer_source_release_tests.rs"]
mod source_release_tests;

/// Maps filenames, full names, or paths to schema subject names.
pub struct KafkaProducerAdapter {
    delivery: galadril_ingestion_delivery::DeliveryKey,
    producer: FutureProducer,
    codec: SchemaCodec,
}

impl KafkaProducerAdapter {
    /// Creates a producer and registers local schemas with the registry.
    ///
    /// # Errors
    ///
    /// Returns an error if the producer or registry settings are invalid, or
    /// schema planning, compilation, or registration fails.
    pub async fn new(
        brokers: &str,
        registry_url: &str,
        raw_schemas: Vec<(PathBuf, String)>,
    ) -> Result<Self> {
        let delivery = tokio::task::spawn_blocking(
            galadril_ingestion_delivery::DeliveryKey::load,
        )
        .await??;
        Self::with_delivery_key(brokers, registry_url, raw_schemas, delivery)
            .await
    }

    #[cfg(test)]
    pub(super) async fn fixture(
        brokers: &str,
        registry_url: &str,
        raw_schemas: Vec<(PathBuf, String)>,
    ) -> Result<Self> {
        Self::with_delivery_key(
            brokers,
            registry_url,
            raw_schemas,
            galadril_ingestion_delivery::DeliveryKey::from_bytes(&[37; 32]),
        )
        .await
    }

    async fn with_delivery_key(
        brokers: &str,
        registry_url: &str,
        raw_schemas: Vec<(PathBuf, String)>,
        delivery: galadril_ingestion_delivery::DeliveryKey,
    ) -> Result<Self> {
        let config = ClientConfig::new()
            .set("bootstrap.servers", brokers)
            .set("message.timeout.ms", "5000")
            .set("acks", "all")
            .set("socket.timeout.ms", "4000")
            .set("metadata.request.timeout.ms", "4000")
            .clone();

        let producer: FutureProducer =
            config.create().context("Failed to create Kafka producer")?;

        let codec = SchemaCodec::new(registry_url, raw_schemas).await?;
        tracing::info!(
            event.name = "kafka.producer.ready",
            ?brokers,
            schema_cache_size = codec.registered_names(),
            "kafka producer ready"
        );

        Ok(Self {
            delivery,
            producer,
            codec,
        })
    }
}

#[async_trait]
impl EventProducer for KafkaProducerAdapter {
    async fn encode(
        &self,
        _topic: &str,
        schema_ref: Option<&str>,
        _key: &str,
        payload: &serde_json::Value,
        _identity: &PipelineIdentity,
    ) -> Result<Vec<u8>> {
        self.codec.bundled(schema_ref, payload).await
    }

    async fn encode_versioned(
        &self,
        _topic: &str,
        schema: &PublishedAvro,
        _key: &str,
        payload: &serde_json::Value,
        _identity: &PipelineIdentity,
    ) -> Result<Vec<u8>> {
        self.codec.versioned(schema, payload).await
    }

    async fn deliver(
        &self,
        topic: &str,
        key: &str,
        encoded: &[u8],
        identity: &PipelineIdentity,
    ) -> Result<()> {
        let trace_carrier = current_w3c_carrier();
        let mut headers = OwnedHeaders::new();
        for (header_key, header_value) in
            trace_carrier.entries().into_iter().flatten()
        {
            headers = headers.insert(Header {
                key: header_key,
                value: Some(header_value),
            });
        }
        for (header_key, header_value) in identity.header_entries() {
            headers = headers.insert(Header {
                key: header_key,
                value: Some(header_value),
            });
        }
        let tag = self.delivery.sign(galadril_ingestion_delivery::Frame {
            topic,
            key: key.as_bytes(),
            tenant: identity.tenant_id(),
            pipeline: identity.pipeline_id(),
            revision: identity.revision_id(),
            payload: encoded,
        });
        headers = headers.insert(Header {
            key: galadril_ingestion_delivery::HEADER,
            value: Some(tag.as_ref()),
        });
        let record = FutureRecord::to(topic)
            .key(key)
            .payload(encoded)
            .headers(headers);

        self.producer
            .send(record, Duration::from_secs(5))
            .await
            .map_err(|(err, _)| anyhow!("kafka transfer failure: {err:?}"))?;

        tracing::debug!(
            event.name = "kafka.event.published",
            %topic,
            tenant_id = %identity.tenant_id(),
            pipeline_id = %identity.pipeline_id(),
            revision_id = %identity.revision_id(),
            traceparent = trace_carrier.get("traceparent"),
            "event published"
        );
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use anyhow::bail;

    use super::*;

    type PublishedCall = (String, Option<String>, String, serde_json::Value);
    type PublishedCalls = Vec<PublishedCall>;

    struct EventProducerMock {
        pub calls: Mutex<PublishedCalls>,
    }

    #[async_trait]
    impl EventProducer for EventProducerMock {
        async fn encode(
            &self,
            topic: &str,
            schema_ref: Option<&str>,
            key: &str,
            payload: &serde_json::Value,
            _: &PipelineIdentity,
        ) -> Result<Vec<u8>> {
            let mut lock = self
                .calls
                .lock()
                .map_err(|_| anyhow!("event producer mock lock poisoned"))?;
            lock.push((
                topic.to_string(),
                schema_ref.map(ToString::to_string),
                key.to_string(),
                payload.clone(),
            ));
            Ok(serde_json::to_vec(payload)?)
        }

        async fn encode_versioned(
            &self,
            _topic: &str,
            _schema: &PublishedAvro,
            _key: &str,
            _payload: &serde_json::Value,
            _identity: &PipelineIdentity,
        ) -> Result<Vec<u8>> {
            bail!("Unexpected versioned event")
        }

        async fn deliver(
            &self,
            topic: &str,
            key: &str,
            bytes: &[u8],
            _identity: &PipelineIdentity,
        ) -> Result<()> {
            let calls = self
                .calls
                .lock()
                .map_err(|_| anyhow!("event producer mock lock poisoned"))?;
            let (prepared_topic, _, prepared_key, payload) =
                calls.last().context("missing frame")?;
            anyhow::ensure!(
                prepared_topic == topic &&
                    prepared_key == key &&
                    serde_json::to_vec(payload)? == bytes
            );
            Ok(())
        }
    }

    #[tokio::test]
    async fn avro_lookup_failure_retains_only_the_publication_reason()
    -> Result<()> {
        use rdkafka::mocking::MockCluster;

        let cluster = MockCluster::new(1)?;
        let producer = KafkaProducerAdapter::fixture(
            &cluster.bootstrap_servers(),
            "http://127.0.0.1:1",
            Vec::new(),
        )
        .await?;
        let identity =
            PipelineIdentity::new("tenant", "pipeline", "revision")?;
        let payload = serde_json::json!({"protected": "synthetic-admission"});
        let Err(error) = tokio::time::timeout(
            Duration::from_secs(8),
            producer.encode(
                "raw",
                Some("protected-subject"),
                "source",
                &payload,
                &identity,
            ),
        )
        .await?
        else {
            bail!("The unavailable registry must prevent publication");
        };
        assert_eq!(error.to_string(), "intake.avro.registry_request");
        Ok(())
    }

    #[tokio::test]
    async fn publishes_record_with_immutable_identity_headers() -> Result<()> {
        use rdkafka::consumer::{Consumer, StreamConsumer};
        use rdkafka::message::{Headers, Message};
        use rdkafka::mocking::MockCluster;

        let cluster = MockCluster::new(1)?;
        let topic = "raw-records";
        cluster.create_topic(topic, 1, 1)?;
        let brokers = cluster.bootstrap_servers();
        let producer = KafkaProducerAdapter::fixture(
            &brokers,
            "http://127.0.0.1:1",
            Vec::new(),
        )
        .await?;
        let identity =
            PipelineIdentity::new("tenant", "pipeline", "revision")?;
        let payload = serde_json::json!({"data": "sample"});
        let bytes = producer
            .encode(topic, None, "stable-key", &payload, &identity)
            .await?;
        producer
            .deliver(topic, "stable-key", &bytes, &identity)
            .await?;

        let mut config = ClientConfig::new();
        config
            .set("bootstrap.servers", brokers)
            .set("group.id", "intake-publisher-regression")
            .set("enable.auto.commit", "false")
            .set("auto.offset.reset", "earliest");
        let consumer: StreamConsumer = config.create()?;
        consumer.subscribe(&[topic])?;
        let message =
            tokio::time::timeout(Duration::from_secs(10), consumer.recv())
                .await??;
        assert_eq!(message.key(), Some(b"stable-key".as_slice()));
        let body = message.payload().context("missing record payload")?;
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(body)?,
            payload
        );

        let headers = message.headers().context("missing record headers")?;
        assert!(
            producer.delivery.accepts(
                galadril_ingestion_delivery::Frame {
                    topic,
                    key: b"stable-key",
                    tenant: identity.tenant_id(),
                    pipeline: identity.pipeline_id(),
                    revision: identity.revision_id(),
                    payload: body,
                },
                headers
                    .iter()
                    .filter(|header| header.key ==
                        galadril_ingestion_delivery::HEADER)
                    .map(|header| header.value)
            )
        );
        for (key, value) in identity.header_entries() {
            assert!(headers.iter().any(|header| header.key == key &&
                header.value == Some(value.as_bytes())));
        }
        Ok(())
    }

    #[tokio::test]
    async fn test_mock_event_producer_publish() -> Result<()> {
        let mock = EventProducerMock {
            calls: Mutex::new(vec![]),
        };
        let test_payload = serde_json::json!({"id": "123"});
        let identity =
            PipelineIdentity::new("tenant_a", "daily", "revision_a")?;

        let frame = mock
            .encode(
                "test-topic",
                Some("com.galadril.user.Profile"),
                "key-1",
                &test_payload,
                &identity,
            )
            .await?;

        mock.deliver("test-topic", "key-1", &frame, &identity)
            .await?;
        let calls = mock
            .calls
            .lock()
            .map_err(|_| anyhow!("event producer mock lock poisoned"))?;
        let [(topic, schema, key, payload)] = calls.as_slice() else {
            anyhow::bail!("Expected one recorded publish call");
        };
        assert_eq!(topic, "test-topic");
        assert_eq!(schema.as_deref(), Some("com.galadril.user.Profile"));
        assert_eq!(key, "key-1");
        assert_eq!(*payload, test_payload);
        Ok(())
    }

    #[tokio::test]
    async fn test_mock_event_producer_publish_with_file_path_ref() -> Result<()>
    {
        let mock = EventProducerMock {
            calls: Mutex::new(vec![]),
        };
        let test_payload = serde_json::json!({"status": "active"});
        let identity =
            PipelineIdentity::new("tenant_a", "daily", "revision_a")?;

        let frame = mock
            .encode(
                "analytics-topic",
                Some("user.avsc"),
                "key-2",
                &test_payload,
                &identity,
            )
            .await?;

        mock.deliver("analytics-topic", "key-2", &frame, &identity)
            .await?;
        let calls = mock
            .calls
            .lock()
            .map_err(|_| anyhow!("event producer mock lock poisoned"))?;
        let [(_, schema, _, _)] = calls.as_slice() else {
            anyhow::bail!("Expected one recorded publish call");
        };
        assert_eq!(schema.as_deref(), Some("user.avsc"));
        Ok(())
    }
}
