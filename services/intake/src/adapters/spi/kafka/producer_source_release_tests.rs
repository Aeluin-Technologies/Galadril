use std::net::SocketAddr;

use galadril_registry::source_schema::SourceSchema;
use rdkafka::admin::{AdminClient, AdminOptions, NewTopic, TopicReplication};
use rdkafka::client::DefaultClientContext;
use rdkafka::consumer::{Consumer, StreamConsumer};
use rdkafka::message::{Headers, Message};
use schema_registry_converter::async_impl::avro::AvroDecoder;
use schema_registry_converter::async_impl::schema_registry::SrSettings;
use serde_json::{Value, json};
use uuid::Uuid;

use super::*;

const SIGNALPROBE_SCHEMA: &str =
    include_str!("../../../../tests/fixtures/signalprobe_reading.avsc");
const BROKER_TIME: Duration = Duration::from_secs(12);

fn fixture_address(name: &str) -> Result<SocketAddr> {
    let address: SocketAddr = std::env::var(name)?.parse()?;
    anyhow::ensure!(
        address.ip().is_loopback(),
        "fixture address must be loopback"
    );
    Ok(address)
}

/// The two released schemas deliberately share a fullname and a topic.
#[tokio::test]
#[ignore = "requires dedicated loopback Redpanda Kafka and Schema Registry fixture"]
async fn publishes_exact_signalprobe_versions_through_redpanda() -> Result<()>
{
    let brokers = fixture_address("INTAKE_SOURCE_TEST_KAFKA")?.to_string();
    let registry =
        format!("http://{}", fixture_address("INTAKE_SOURCE_TEST_REGISTRY")?);
    let topic = format!("signalprobe-releases-{}", Uuid::new_v4());
    let admin: AdminClient<DefaultClientContext> = ClientConfig::new()
        .set("bootstrap.servers", &brokers)
        .create()?;
    let topics = [NewTopic::new(&topic, 1, TopicReplication::Fixed(1))];
    let admin_options = AdminOptions::new().request_timeout(Some(BROKER_TIME));
    for result in tokio::time::timeout(
        BROKER_TIME,
        admin.create_topics(&topics, &admin_options),
    )
    .await??
    {
        result.map_err(|(_, error)| {
            anyhow!("fixture topic unavailable: {error}")
        })?;
    }

    let producer =
        KafkaProducerAdapter::fixture(&brokers, &registry, Vec::new()).await?;
    let consumer: StreamConsumer = ClientConfig::new()
        .set("bootstrap.servers", &brokers)
        .set("group.id", &topic)
        .set("enable.auto.commit", "false")
        .set("auto.offset.reset", "earliest")
        .create()?;
    consumer.subscribe(&[&topic])?;
    let decoder = AvroDecoder::new(SrSettings::new_builder(registry).build()?);

    let mut revision_two: Value = serde_json::from_str(SIGNALPROBE_SCHEMA)?;
    revision_two
        .get_mut("fields")
        .and_then(Value::as_array_mut)
        .context("Signalprobe fixture fields are missing")?
        .push(
            json!({"name":"health", "type":["null","string"], "default":null}),
        );
    let revision_two = serde_json::to_string(&revision_two)?;
    let mut ids = Vec::new();
    for (revision, schema) in
        [("r1", SIGNALPROBE_SCHEMA), ("r2", revision_two.as_str())]
    {
        let identity =
            PipelineIdentity::new("tenant-a", "signalprobe", revision)?;
        let writer = SourceSchema::from_avro_json(schema.as_bytes())?;
        let published = PublishedAvro::from_publication(
            writer.clone(),
            schema.to_owned(),
        )?;
        let object = "tenant-a/raw/device-events/fixture/reading.json";
        let resource = format!("raw:{object}");
        let payload = json!({
            "id":"reading", "source":"readings", "storage_path":format!("s3://raw/{object}"),
            "count":18,
            "authz":{"tenant":"tenant-a", "source_principal":"service:intake",
                "execution_identity":"service:intake", "authentication_provenance":"https://issuer.example",
                "delegation_id":"fixture-delegation", "requested_permission":"materialize",
                "requested_resource":resource, "gol_admission":"fixture-admission",
                "tuples":[{"resource":resource,"relation":"parent","subject":"tenant:tenant-a"}]}
        });
        let frame = producer
            .encode_versioned(
                &topic, &published, revision, &payload, &identity,
            )
            .await?;
        producer
            .deliver(&topic, revision, &frame, &identity)
            .await?;
        let delivery =
            tokio::time::timeout(BROKER_TIME, consumer.recv()).await??;
        let headers =
            delivery.headers().context("published scope is missing")?;
        for (name, value) in identity.header_entries() {
            assert!(headers.iter().any(|header| {
                header.key == name && header.value == Some(value.as_bytes())
            }));
        }
        let decoded = decoder
            .decode_with_schema(delivery.payload())
            .await?
            .context("published Avro schema is missing")?;
        assert_eq!(
            SourceSchema::from_avro_json(decoded.schema.raw.as_bytes())?,
            writer
        );
        assert_eq!(
            decoded
                .schema
                .parsed
                .name()
                .map(|name| name.fullname(None))
                .as_deref(),
            Some("signalprobe.events.Reading")
        );
        ids.push(decoded.schema.id);
    }
    let [first, second] = ids.as_slice() else {
        anyhow::bail!("expected two schema ids");
    };
    assert_ne!(first, second);
    Ok(())
}
