use std::net::SocketAddr;
use std::path::PathBuf;

use async_trait::async_trait;
use bytes::Bytes;
use rdkafka::consumer::BaseConsumer;
use rdkafka::producer::{FutureProducer, FutureRecord};
use rdkafka::{Offset, TopicPartitionList};
use schema_registry_converter::async_impl::avro::AvroDecoder;
use schema_registry_converter::async_impl::schema_registry::SrSettings;
use serde_json::{Value, json};
use uuid::Uuid;

use super::*;
use crate::adapters::spi::kafka::{KafkaProducerAdapter, ensure_topic};
use crate::application::IngestionService;
use crate::application::router::PipelineRouter;
use crate::domain::ports::{
    AuthzHints, BlobStorage, ObjectMetadata, PipelineCatalog,
    PipelineIdentity, PublishedPipeline,
};

const BROKER_TIME: Duration = Duration::from_secs(8);
const ATTACHMENT: &str =
    "fixture/raw/email/nonce/email-aaaa-bbbb-attachment-0";
const MESSAGE: &str = "fixture/raw/email/nonce/email-aaaa-bbbb.json";
const UNADMITTED: &str = "fixture/raw/email/other/email-aaaa-cccc.json";
const RAW_FIXTURE: &[u8] = br#"{
    "content": "A neutral received message.",
    "metadata": {
        "source_kind": "email", "account_id": "aaaa", "email_id": "bbbb",
        "message_id": "fixture@invalid.example", "sender": "owner@invalid.example",
        "recipients": ["reader@invalid.example"], "subject": "Reading fixture",
        "date": "2026-12-05T00:00:00Z", "references": "", "attachments": []
    }
}"#;

struct MailFixture {
    raw_topic: String,
}

#[async_trait]
impl PipelineCatalog for MailFixture {
    fn authorize_tenant(&self, tenant: &str) -> Result<()> {
        anyhow::ensure!(tenant == "fixture", "Unknown fixture tenant");
        Ok(())
    }

    async fn published(&self, tenant: &str) -> Result<Vec<PublishedPipeline>> {
        self.authorize_tenant(tenant)?;
        Ok(vec![PublishedPipeline {
            identity: PipelineIdentity::new(tenant, "incoming-mail", "revision-1")?,
            definition: json!({"sources":[{
                "id":"mail", "topic":self.raw_topic, "group_id":"email",
                "content_types":["application/json"], "source_kind":"email", "parser":"json",
                "schema_path":"schemas/avro/email.avsc",
                "match_pattern":r"email-[a-f0-9]+-[a-f0-9]+\.json$"
            }]}).to_string(),
        }])
    }
}

struct FinalizedMailFixture;

#[async_trait]
impl crate::domain::permits::IngestionPermit for FinalizedMailFixture {
    async fn authorize(
        &self,
        request: &crate::domain::permits::PermitRequest<'_>,
    ) -> Result<Option<crate::domain::permits::DeliveryPermit>> {
        if request.object_key == ATTACHMENT {
            return Ok(None);
        }
        Ok(Some(crate::domain::permits::DeliveryPermit {
            pipeline_id: "incoming-mail".into(),
            revision_id: "revision-1".into(),
            source_id: "mail".into(),
            gol_admission: request.gol_admission.into(),
        }))
    }
}

#[async_trait]
impl BlobStorage for FinalizedMailFixture {
    async fn download_file(&self, key: &str, e_tag: &str) -> Result<Bytes> {
        anyhow::ensure!(
            key == MESSAGE && e_tag == "\"event-version\"",
            "Unexpected object download"
        );
        Ok(Bytes::from_static(RAW_FIXTURE))
    }

    async fn object_metadata(
        &self,
        bucket: &str,
        key: &str,
    ) -> Result<ObjectMetadata> {
        anyhow::ensure!(bucket == "fixture-raw", "Unexpected bucket");
        let content_type = match key {
            ATTACHMENT => "application/octet-stream",
            MESSAGE | UNADMITTED => "application/json",
            _ => return Err(anyhow!("Unexpected fixture key")),
        };
        use sha2::Digest;
        Ok(ObjectMetadata {
            size: i64::try_from(RAW_FIXTURE.len())?,
            sha256: format!("{:x}", sha2::Sha256::digest(RAW_FIXTURE)),
            e_tag: "\"event-version\"".to_owned(),
            content_type: Some(content_type.to_owned()),
            authorization: AuthzHints {
                tenant: Some("fixture".to_owned()),
                viewers: Vec::new(),
                owner: Some("fixture-owner".to_owned()),
                source_principal: Some("service:gateway".to_owned()),
                permission: Some("ingest".to_owned()),
                resource: Some(format!("raw:{key}")),
                authentication_provenance: Some(
                    "https://issuer.invalid".to_owned(),
                ),
                delegation_id: Some("fixture-delegation".to_owned()),
                gol_admission: (key != UNADMITTED)
                    .then(|| "fixture-opaque-admission".to_owned()),
            },
        })
    }
}

fn fixture_address(name: &str) -> Result<SocketAddr> {
    let address: SocketAddr = std::env::var(name)?.parse()?;
    anyhow::ensure!(
        address.ip().is_loopback(),
        "The broker must be an isolated fixture"
    );
    Ok(address)
}

#[tokio::test]
#[ignore = "requires dedicated loopback Redpanda Kafka and Schema Registry fixture"]
async fn mail_notification_commits_only_the_admitted_avro_message()
-> Result<()> {
    let brokers = fixture_address("INTAKE_SOURCE_TEST_KAFKA")?.to_string();
    let registry =
        format!("http://{}", fixture_address("INTAKE_SOURCE_TEST_REGISTRY")?);
    let unique = Uuid::new_v4();
    let raw_topic = format!("mail-observation-{unique}");
    let notification_topic = format!("object-notifications-{unique}");
    let group = format!("intake-mail-{unique}");
    let mut config = ClientConfig::new();
    config
        .set("bootstrap.servers", &brokers)
        .set("group.id", &group);
    ensure_topic(&config, &raw_topic).await?;
    let schemas = [
        (
            "authz.avsc",
            include_str!("../../../../../../schemas/avro/authz.avsc"),
        ),
        (
            "observation_context.avsc",
            include_str!(
                "../../../../../../schemas/avro/observation_context.avsc"
            ),
        ),
        (
            "email.avsc",
            include_str!("../../../../../../plugins/utils/src/galadril_plugins/utils/email.avsc"),
        ),
    ]
    .into_iter()
    .map(|(name, schema)| {
        (PathBuf::from("schemas/avro").join(name), schema.to_owned())
    })
    .collect();
    let producer =
        KafkaProducerAdapter::fixture(&brokers, &registry, schemas).await?;
    let intake = IngestionService::new(
        Box::new(FinalizedMailFixture),
        Box::new(producer),
        PipelineRouter::new(
            Box::new(MailFixture {
                raw_topic: raw_topic.clone(),
            }),
            4,
        ),
        Box::new(FinalizedMailFixture),
    );
    let consumer = KafkaConsumerAdapter::new(
        &brokers,
        &group,
        &notification_topic,
        &intake,
    )
    .await?;
    let notifications: FutureProducer = config.create()?;
    for key in [ATTACHMENT, MESSAGE, UNADMITTED] {
        let body = serde_json::to_vec(&json!({"Records":[{
            "eventName":"s3:ObjectCreated:Copy", "eventTime":"2026-12-05T00:00:00Z",
            "s3":{"bucket":{"name":"fixture-raw"},"object":{"key":key,"eTag":"event-version"}}
        }]}))?;
        notifications
            .send(
                FutureRecord::to(&notification_topic)
                    .key(key)
                    .payload(&body),
                BROKER_TIME,
            )
            .await
            .map_err(|(error, _)| error)?;
    }
    let outcome =
        tokio::time::timeout(BROKER_TIME * 2, consumer.run()).await?;
    assert!(
        matches!(outcome, Err(error) if format!("{error:#}").contains("GOL admission is required"))
    );

    let inspector: BaseConsumer = config.create()?;
    let mut query = TopicPartitionList::new();
    query.add_partition(&notification_topic, 0);
    let offsets = inspector.committed_offsets(query, BROKER_TIME)?;
    let offset = offsets
        .find_partition(&notification_topic, 0)
        .context("Missing notification offset")?;
    offset.error()?;
    assert_eq!(offset.offset(), Offset::Offset(2));
    assert_eq!(
        inspector.fetch_watermarks(&raw_topic, 0, BROKER_TIME)?,
        (0, 1)
    );

    let raw: StreamConsumer = config
        .set("group.id", format!("mail-observer-{unique}"))
        .set("auto.offset.reset", "earliest")
        .create()?;
    raw.subscribe(&[&raw_topic])?;
    let delivery = tokio::time::timeout(BROKER_TIME, raw.recv()).await??;
    let expected =
        PipelineIdentity::new("fixture", "incoming-mail", "revision-1")?;
    let headers = delivery.headers().context("missing revision headers")?;
    for (name, value) in expected.header_entries() {
        assert!(headers.iter().any(|header| header.key == name &&
            header.value == Some(value.as_bytes())));
    }
    let decoder = AvroDecoder::new(SrSettings::new_builder(registry).build()?);
    let decoded = decoder
        .decode_with_schema(delivery.payload())
        .await?
        .context("No Avro mail value")?;
    assert_eq!(
        decoded
            .name
            .context("Missing Avro record name")?
            .fullname(None),
        "com.galadril.raw.Email"
    );
    let record: Value = apache_avro::from_value(&decoded.value)?;
    assert_eq!(
        record.pointer("/content"),
        Some(&json!("A neutral received message."))
    );
    assert_eq!(
        record.pointer("/metadata/message_id"),
        Some(&json!("fixture@invalid.example"))
    );
    assert_eq!(
        record.pointer("/observation/source/source_id"),
        Some(&json!("mail"))
    );
    assert_eq!(
        record.pointer("/observation/source/source_kind"),
        Some(&json!("email"))
    );
    assert_eq!(
        record.pointer("/authz/gol_admission"),
        Some(&json!("fixture-opaque-admission"))
    );
    assert_eq!(
        record.pointer("/authz/requested_resource"),
        Some(&json!(format!("raw:{MESSAGE}")))
    );
    Ok(())
}
