//! The real mail schema and projection over a test-only loopback broker.
//! Camel separately owns notification offsets and live journal admission.

use std::path::PathBuf;

use anyhow::{Context, Result, anyhow};
use async_trait::async_trait;
use bytes::Bytes;
use galadril_ingestion_bronze::adapters::spi::kafka::{
    SchemaCodec, decode_notification,
};
use galadril_ingestion_bronze::application::router::PipelineRouter;
use galadril_ingestion_bronze::application::{Evidence, prepare_batch};
use galadril_ingestion_bronze::domain::permits::{
    DeliveryPermit, PermitPhase,
};
use galadril_ingestion_bronze::domain::ports::{
    AuthzHints, BlobStorage, ObjectMetadata, PipelineCatalog,
    PipelineIdentity, PublishedPipeline,
};
use schema_registry_converter::async_impl::avro::AvroDecoder;
use schema_registry_converter::async_impl::schema_registry::SrSettings;
use serde_json::{Value, json};

use super::Broker;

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

#[tokio::test]
#[ignore = "requires dedicated loopback Redpanda Kafka and Schema Registry fixture"]
async fn mail_projection_round_trips_only_the_admitted_message() -> Result<()>
{
    let broker = Broker::start().await?;
    let schemas = [
        (
            "authz.avsc",
            include_str!("../../../../../schemas/avro/authz.avsc"),
        ),
        (
            "observation_context.avsc",
            include_str!(
                "../../../../../schemas/avro/observation_context.avsc"
            ),
        ),
        (
            "email.avsc",
            include_str!("../../../../../plugins/utils/src/galadril_plugins/utils/email.avsc"),
        ),
    ]
    .into_iter()
    .map(|(name, schema)| {
        (PathBuf::from("schemas/avro").join(name), schema.to_owned())
    })
    .collect();
    let codec = SchemaCodec::new(&broker.registry, schemas).await?;
    let router = PipelineRouter::new(
        Box::new(MailFixture {
            raw_topic: broker.topic.clone(),
        }),
        1,
    );
    let pin = DeliveryPermit {
        pipeline_id: "incoming-mail".into(),
        revision_id: "revision-1".into(),
        source_id: "mail".into(),
        gol_admission: "fixture-opaque-admission".into(),
    };
    let storage = FinalizedMailFixture;
    let mut replies = Vec::new();
    for key in [ATTACHMENT, MESSAGE, UNADMITTED] {
        let body = serde_json::to_vec(&json!({"Records":[{
            "eventName":"s3:ObjectCreated:Copy", "eventTime":"2026-12-05T00:00:00Z",
            "s3":{"bucket":{"name":"fixture-raw"},"object":{"key":key,"eTag":"event-version"}}
        }]}))?;
        let event = decode_notification(&body)?
            .next()
            .context("missing notification")??;
        let head = storage.object_metadata(&event.bucket, &event.key).await?;
        let evidence = Evidence::bind(event, head);
        if key == UNADMITTED {
            assert!(evidence.is_err());
            continue;
        }
        let evidence = evidence?;
        let read = evidence.request(PermitPhase::Read)?;
        let route = router
            .admitted(read.tenant, read.object_key, read.media_type, &pin)
            .await;
        if key == ATTACHMENT {
            assert!(route.is_err());
            continue;
        }
        let route = route?;
        assert_eq!(route.topic, broker.topic);
        let runtime = evidence.runtime(&pin.gol_admission)?;
        let frames =
            prepare_batch(&storage, &codec, &evidence, &route, &runtime)
                .await?;
        for (id, frame) in frames {
            replies.push(broker.transfer(&route.identity, &id, &frame).await?);
        }
    }
    let [wire] = replies.as_slice() else {
        anyhow::bail!("unexpected mail frame count")
    };
    let registry = SrSettings::new_builder(broker.registry).build()?;
    let decoder = AvroDecoder::new(registry);
    let decoded = decoder
        .decode_with_schema(Some(wire))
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
