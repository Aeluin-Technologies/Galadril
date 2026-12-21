//! Confluent Avro reception and Gateway-protected Kafka entry dispatch.

use std::borrow::Cow;
use std::collections::{BTreeSet, HashMap};
use std::ffi::OsStr;
use std::io::Read;
use std::num::NonZeroU64;
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use apache_avro::types::Value as AvroValue;
use apache_avro::{Schema, from_avro_datum};
use chrono::{DateTime, SecondsFormat, Utc};
use galadril_registry::source_schema::{
    MAX_SOURCE_SCHEMA_BYTES, SourceSchema,
};
use moka::future::Cache;
use opentelemetry::trace::TraceContextExt;
use rdkafka::consumer::{CommitMode, Consumer, StreamConsumer};
use rdkafka::message::{BorrowedMessage, Headers, Message};
use rdkafka::{ClientConfig, TopicPartitionList};
use schema_registry_converter::async_impl::avro::AvroDecoder;
use schema_registry_converter::async_impl::schema_registry::SrSettings;
use schema_registry_converter::avro_common::AvroSchema;
use serde::Serialize;
use serde_json::{Map, Value};
use thiserror::Error;
use tracing::Instrument;
use tracing_opentelemetry::OpenTelemetrySpanExt;
use uuid::Uuid;

use crate::admission::{
    AdmissionError, PipelineCommand, admit_source, parse_publication_headers,
};
use crate::command_input::CommandInputDigest;
use crate::gol::{
    CommandAdmission, GolError, GolHandoff, GolPublicationGate,
    GolPublishError, GolTransferScope,
};
use crate::ingress::{DispatchError, entry_commands_with_admission};
use crate::ingress_observation::{NormalizationError, normalize_intake};
use crate::kafka::{BrokerError, BrokerTarget, KafkaPublisher, trace_context};
use crate::publication::{
    Publication, PublicationCatalog, PublicationId, ResourceClass,
    RoutingStrategy, SourceRoute, StepKind, StepRoute,
};

const MAX_RECORD_BYTES: usize = 1_048_576;
const SCHEMA_TIMEOUT: Duration = Duration::from_secs(5);
const PACKAGED_AVRO: &[&str] = &[
    "audio.avsc",
    "document.avsc",
    "image.avsc",
    "sensor.avsc",
    "text.avsc",
    "transaction.avsc",
    "video.avsc",
];

/// Ingress errors contain no source paths, Kafka payloads, or admission
/// handles.
#[derive(Debug, Error)]
pub enum IngressError {
    /// Trusted service settings or source schemas could not be loaded.
    #[error("invalid Kafka ingress configuration")]
    Configuration,
    /// The Kafka consumer could not receive a record.
    #[error("Kafka source receive failed")]
    Receive,
    /// The broker payload is missing, oversized, or invalid Confluent Avro.
    #[error("invalid Confluent Avro frame")]
    Frame,
    /// Schema Registry could not supply a valid immutable schema.
    #[error("Avro schema is unavailable")]
    SchemaUnavailable,
    /// The record name and topic match no unambiguous source in the
    /// publication.
    #[error("record schema does not match the published source")]
    SourceSchema,
    /// Source identity is missing or fails exact publication matching.
    #[error(transparent)]
    Admission(#[from] AdmissionError),
    /// The decoded Intake record violates the canonical contract.
    #[error(transparent)]
    Normalization(#[from] NormalizationError),
    /// The compiled entry route could not produce a command.
    #[error(transparent)]
    Dispatch(#[from] DispatchError),
    /// Gateway refused live admission of the command.
    #[error(transparent)]
    Authorization(#[from] GolError),
    /// Gateway could not complete one confirmed entry or lineage release.
    #[error(transparent)]
    Publish(#[from] GolPublishError<BrokerError>),
    /// Kafka could not acknowledge the settled record.
    #[error("Kafka source acknowledgement failed")]
    Commit,
}

impl IngressError {
    fn is_rejected_record(&self) -> bool {
        matches!(
            self,
            Self::Authorization(GolError::DeliveryRetired) |
                Self::Frame |
                Self::SourceSchema |
                Self::Normalization(_) |
                Self::Admission(
                    AdmissionError::InvalidHeaders |
                        AdmissionError::SourceRouteMismatch |
                        AdmissionError::UnknownPublication
                ) |
                Self::Dispatch(DispatchError::InvalidRecord)
        )
    }
}

/// A source delivery can settle only after all of its effects have settled.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum IngressOutcome {
    /// Every declared entry command and its accepted lineage was confirmed.
    Published(usize),
    /// The record was rejected before obtaining a publication permission.
    Rejected,
}

/// Root Avro record identities loaded from an operator-controlled schema set.
#[derive(Default)]
pub struct TrustedSchemas {
    records: HashMap<String, Arc<SchemaIdentity>>,
}

struct SchemaIdentity {
    name: String,
    pinned: Option<PinnedSchema>,
}

struct PinnedSchema {
    identity: SourceSchema,
    structure: [u8; 32],
}

impl SchemaIdentity {
    fn new(name: String, document: &[u8], parsed: Option<&Schema>) -> Self {
        let pinned = parsed.and_then(|parsed| {
            let identity = SourceSchema::from_avro_json(document).ok()?;
            let structure = SourceSchema::structure_sha256(parsed).ok()?;
            Some(PinnedSchema {
                identity,
                structure,
            })
        });
        Self { name, pinned }
    }

    fn mounted(bytes: &[u8]) -> Result<Option<Self>, IngressError> {
        let Some(name) = record_name(bytes)? else {
            return Ok(None);
        };
        // Legacy built-in roots may reference other mounted Avro documents.
        // A pinned plugin schema must compile as a self-contained document.
        let parsed = std::str::from_utf8(bytes)
            .ok()
            .and_then(|document| Schema::parse_str(document).ok());
        Ok(Some(Self::new(name, bytes, parsed.as_ref())))
    }
}

impl TrustedSchemas {
    /// Loads the built-in and custom Intake records from one trusted mount.
    ///
    /// The mount supplies filename and schemas/avro aliases. A publication
    /// selects those aliases without opening a path on the host. Projected
    /// files may resolve through symlinks contained in the mount.
    ///
    /// # Errors
    ///
    /// Rejects missing built-in record schemas, invalid documents, and paths
    /// that do not resolve to bounded regular files inside the mount.
    pub fn packaged(directory: &Path) -> Result<Self, IngressError> {
        let root = directory
            .canonicalize()
            .map_err(|_| IngressError::Configuration)?;
        let entries =
            root.read_dir().map_err(|_| IngressError::Configuration)?;
        let mut schemas = Self::default();
        for entry in entries {
            let path = entry.map_err(|_| IngressError::Configuration)?.path();
            if path.extension().and_then(OsStr::to_str) != Some("avsc") {
                continue;
            }

            let bytes = read_mounted_schema(&root, &path)?;
            let Some(schema) = SchemaIdentity::mounted(&bytes)? else {
                continue;
            };
            let schema = Arc::new(schema);
            let filename = path
                .file_name()
                .and_then(OsStr::to_str)
                .ok_or(IngressError::Configuration)?;
            schemas.insert_schema(filename, Arc::clone(&schema))?;
            schemas.insert_schema(
                &format!("avro/{filename}"),
                Arc::clone(&schema),
            )?;
            schemas
                .insert_schema(&format!("schemas/avro/{filename}"), schema)?;
        }

        if PACKAGED_AVRO
            .iter()
            .any(|name| !schemas.records.contains_key(*name))
        {
            return Err(IngressError::Configuration);
        }
        Ok(schemas)
    }

    /// Registers the qualified Avro record accepted for an authored locator.
    ///
    /// # Errors
    ///
    /// Rejects an empty locator, duplicate binding, or malformed root record.
    pub fn register(
        &mut self,
        locator: &str,
        json: &[u8],
    ) -> Result<(), IngressError> {
        let schema = SchemaIdentity::mounted(json)?
            .ok_or(IngressError::Configuration)?;
        self.insert_schema(locator, Arc::new(schema))
    }

    fn insert_schema(
        &mut self,
        locator: &str,
        schema: Arc<SchemaIdentity>,
    ) -> Result<(), IngressError> {
        if locator.is_empty() || self.records.contains_key(locator) {
            return Err(IngressError::Configuration);
        }

        self.records.insert(locator.to_owned(), schema);
        Ok(())
    }

    fn resolve(&self, route: &SourceRoute) -> Option<&SchemaIdentity> {
        let mounted = self.records.get(route.schema_path())?;
        if let Some(expected) = route.source_schema() &&
            mounted
                .pinned
                .as_ref()
                .is_none_or(|pin| pin.identity != *expected)
        {
            return None;
        }
        Some(mounted)
    }
}

fn read_mounted_schema(
    root: &Path,
    path: &Path,
) -> Result<Vec<u8>, IngressError> {
    let path = path
        .canonicalize()
        .map_err(|_| IngressError::Configuration)?;
    if !path.starts_with(root) || !path.is_file() {
        return Err(IngressError::Configuration);
    }
    let file =
        std::fs::File::open(path).map_err(|_| IngressError::Configuration)?;
    let mut bytes = Vec::new();
    file.take(MAX_SOURCE_SCHEMA_BYTES as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| IngressError::Configuration)?;
    if bytes.len() > MAX_SOURCE_SCHEMA_BYTES {
        return Err(IngressError::Configuration);
    }

    Ok(bytes)
}

fn record_name(bytes: &[u8]) -> Result<Option<String>, IngressError> {
    let document: Value = serde_json::from_slice(bytes)
        .map_err(|_| IngressError::Configuration)?;
    if document.get("type").and_then(Value::as_str) != Some("record") {
        return Ok(None);
    }

    let name = document
        .get("name")
        .and_then(Value::as_str)
        .filter(|name| !name.is_empty())
        .ok_or(IngressError::Configuration)?;
    let qualified = match document.get("namespace") {
        Some(Value::String(namespace))
            if !namespace.is_empty() && !name.contains('.') =>
        {
            format!("{namespace}.{name}")
        },
        Some(Value::String(_) | Value::Null) | None => name.to_owned(),
        Some(_) => return Err(IngressError::Configuration),
    };

    Ok(Some(qualified))
}

struct CachedSchema {
    schema: Arc<AvroSchema>,
    identity: SchemaIdentity,
}

struct IngressDecoder {
    delivery: galadril_ingestion_delivery::DeliveryKey,
    schema_registry: SrSettings,
    schemas: TrustedSchemas,
    cache: Cache<u32, Arc<CachedSchema>>,
}

impl IngressDecoder {
    async fn commands(
        &self,
        catalogue: &PublicationCatalog,
        message: &BorrowedMessage<'_>,
        occurred_at: DateTime<Utc>,
    ) -> Result<Vec<PipelineCommand>, IngressError> {
        let identity = source_identity(message)?;
        let publication = catalogue
            .get(&identity)
            .ok_or(AdmissionError::UnknownPublication)?;
        let bytes = message.payload().ok_or(IngressError::Frame)?;
        let frame = galadril_ingestion_delivery::Frame {
            topic: message.topic(),
            key: message.key().ok_or(IngressError::Frame)?,
            tenant: identity.tenant_id(),
            pipeline: identity.pipeline_id(),
            revision: identity.revision_id(),
            payload: bytes,
        };
        validate_delivery(&self.delivery, frame, || wire_headers(message))?;
        let (schema_id, mut datum) = confluent_frame(bytes)?;
        let schema = self.load_schema(schema_id, bytes).await?;

        let value = from_avro_datum(&schema.schema.parsed, &mut datum, None)
            .map_err(|_| IngressError::Frame)?;
        if !datum.is_empty() {
            return Err(IngressError::Frame);
        }
        let Value::Object(payload) = avro_json(value)? else {
            return Err(IngressError::Frame);
        };

        let topic = message.topic();
        let source_id = select_source(
            publication,
            &self.schemas,
            topic,
            &schema.identity,
            source_hint(&payload),
        )
        .ok_or(IngressError::SourceSchema)?;
        let record = normalize_intake(
            identity.tenant_id(),
            source_id,
            payload,
            occurred_at,
        )?;
        let source = admit_source(
            catalogue,
            &identity,
            identity.tenant_id(),
            source_id,
            topic,
        )?;
        let (record, admission) = record.into_admitted_parts();

        Ok(entry_commands_with_admission(
            &source,
            record,
            admission,
            occurred_at,
        )?)
    }

    async fn load_schema(
        &self,
        id: u32,
        bytes: &[u8],
    ) -> Result<Arc<CachedSchema>, IngressError> {
        self.cache
            .try_get_with(id, async {
                // The converter owns an unbounded cache. Restrict its lifetime
                // to this shared miss and retain only the
                // schema in the bounded cache.
                let decoder = AvroDecoder::new(self.schema_registry.clone());
                let response = decoder
                    .decode_with_schema(Some(bytes))
                    .await
                    .map_err(|error| {
                        if error.retriable {
                            IngressError::SchemaUnavailable
                        } else {
                            IngressError::Frame
                        }
                    })?
                    .ok_or(IngressError::Frame)?;
                let Schema::Record(root) = &response.schema.parsed else {
                    return Err(IngressError::SourceSchema);
                };
                let identity = SchemaIdentity::new(
                    root.name.fullname(None),
                    response.schema.raw.as_bytes(),
                    Some(&response.schema.parsed),
                );
                Ok(Arc::new(CachedSchema {
                    schema: response.schema,
                    identity,
                }))
            })
            .await
            .map_err(|error| match error.as_ref() {
                IngressError::Frame => IngressError::Frame,
                IngressError::SourceSchema => IngressError::SourceSchema,
                _ => IngressError::SchemaUnavailable,
            })
    }
}

/// Raw Kafka consumer with no automatic offset commits.
pub struct IngressKafka {
    consumer: StreamConsumer,
    decoder: IngressDecoder,
}

/// A broker-owned raw record whose offset has not advanced.
pub struct SourceDelivery<'a>(BorrowedMessage<'a>);

impl SourceDelivery<'_> {
    /// Returns the immutable source publication declared by Intake's headers.
    ///
    /// # Errors
    ///
    /// Rejects missing or inconsistent publication headers.
    pub fn publication_identity(
        &self,
    ) -> Result<PublicationId, AdmissionError> {
        source_identity(&self.0)
    }
}

fn source_identity(
    message: &BorrowedMessage<'_>,
) -> Result<PublicationId, AdmissionError> {
    parse_publication_headers(wire_headers(message))
}

fn wire_headers<'a>(
    message: &'a BorrowedMessage<'_>,
) -> impl Iterator<Item = (&'a str, Option<&'a [u8]>)> {
    message
        .headers()
        .into_iter()
        .flat_map(Headers::iter)
        .map(|header| (header.key, header.value))
}

fn validate_delivery<'a, I>(
    delivery: &galadril_ingestion_delivery::DeliveryKey,
    frame: galadril_ingestion_delivery::Frame<'_>,
    headers: impl Fn() -> I,
) -> Result<(), AdmissionError>
where
    I: Iterator<Item = (&'a str, Option<&'a [u8]>)>,
{
    let tags = headers()
        .filter(|(name, _)| {
            name.eq_ignore_ascii_case(galadril_ingestion_delivery::HEADER)
        })
        .map(|(_, value)| value);
    if !delivery.accepts(frame, tags) {
        tracing::warn!(
            event.name = "ingestion.delivery.rejected",
            "Invalid Intake delivery signature"
        );
        return Err(AdmissionError::InvalidHeaders);
    }

    validate_binary_profile(frame.key, headers())
}

/// The MAC authenticates the key and frame. The required profile can only
/// repeat the verified key and fixed constants. It conveys no authority.
fn validate_binary_profile<'a>(
    key: &[u8],
    headers: impl Iterator<Item = (&'a str, Option<&'a [u8]>)>,
) -> Result<(), AdmissionError> {
    let mut required: [(&str, Option<&[u8]>); 5] = [
        ("ce_specversion", Some(b"1.0")),
        ("ce_id", Some(key)),
        ("ce_source", Some(b"urn:galadril:intake")),
        ("ce_type", Some(b"io.galadril.ingestion.observation.v1")),
        ("content-type", Some(b"application/avro")),
    ];
    for (name, value) in headers {
        if !is_profile_header(name) {
            continue;
        }
        let (_, expected) = required
            .iter_mut()
            .find(|(field, _)| *field == name)
            .ok_or(AdmissionError::InvalidHeaders)?;
        if value.is_none() || expected.take() != value {
            return Err(AdmissionError::InvalidHeaders);
        }
    }

    if required.iter().any(|(_, field)| field.is_some()) ||
        !is_observation_key(key)
    {
        return Err(AdmissionError::InvalidHeaders);
    }
    Ok(())
}

fn is_profile_header(name: &str) -> bool {
    name.eq_ignore_ascii_case("content-type") ||
        name.get(..3)
            .is_some_and(|prefix| prefix.eq_ignore_ascii_case("ce_"))
}

fn is_observation_key(key: &[u8]) -> bool {
    let Ok(id) = Uuid::try_parse_ascii(key) else {
        return false;
    };
    let mut buffer = Uuid::encode_buffer();
    let canonical = id.hyphenated().encode_lower(&mut buffer);
    id.get_variant() == uuid::Variant::RFC4122 &&
        id.get_version() == Some(uuid::Version::Sha1) &&
        canonical.as_bytes() == key
}

impl IngressKafka {
    /// Creates a source consumer and a bounded, single-flight schema cache.
    ///
    /// # Errors
    ///
    /// Fails for invalid Kafka or Schema Registry client configuration.
    pub fn connect(
        brokers: &str,
        group: &str,
        schema_registry: &str,
        schemas: TrustedSchemas,
        schema_capacity: NonZeroU64,
    ) -> Result<Self, IngressError> {
        let consumer = ClientConfig::new()
            .set("bootstrap.servers", brokers)
            .set("group.id", group)
            .set("enable.auto.commit", "false")
            .set("enable.auto.offset.store", "false")
            .set("auto.offset.reset", "earliest")
            .set("max.poll.interval.ms", "900000")
            .create()
            .map_err(|_| IngressError::Configuration)?;
        let schema_registry =
            SrSettings::new_builder(schema_registry.to_owned())
                .set_timeout(SCHEMA_TIMEOUT)
                .build()
                .map_err(|_| IngressError::Configuration)?;
        let decoder = IngressDecoder {
            delivery: galadril_ingestion_delivery::DeliveryKey::load()
                .map_err(|_| IngressError::Configuration)?,
            schema_registry,
            schemas,
            cache: Cache::new(schema_capacity.get()),
        };

        Ok(Self { consumer, decoder })
    }

    /// Applies source topics from a freshly validated publication snapshot.
    /// An unchanged topic set leaves the current consumer assignment intact.
    ///
    /// Returns whether any topics are subscribed. Compose with a paused
    /// receive loop when an empty publication snapshot has no source
    /// topics.
    ///
    /// # Errors
    ///
    /// Refuses unregistered schema locators and invalid broker topic bindings.
    pub fn subscribe(
        &self,
        publications: &PublicationCatalog,
    ) -> Result<bool, IngressError> {
        let mut topics = BTreeSet::new();
        for publication in publications.publications() {
            for (_, source) in publication.sources() {
                if source.source_schema_structure().is_none() &&
                    self.decoder.schemas.resolve(source).is_none()
                {
                    return Err(IngressError::Configuration);
                }
                topics.insert(source.topic());
            }
        }
        let current = self
            .consumer
            .subscription()
            .map_err(|_| IngressError::Configuration)?;
        if subscription_matches(&current, &topics) {
            return Ok(!topics.is_empty());
        }
        if topics.is_empty() {
            self.consumer.unsubscribe();
            return Ok(false);
        }

        self.consumer
            .subscribe(&topics.into_iter().collect::<Vec<_>>())
            .map_err(|_| IngressError::Configuration)?;
        Ok(true)
    }

    /// Receives one pending source delivery without committing an offset.
    ///
    /// # Errors
    ///
    /// Reports Kafka receive failures.
    pub async fn receive(&self) -> Result<SourceDelivery<'_>, IngressError> {
        self.consumer
            .recv()
            .await
            .map(SourceDelivery)
            .map_err(|_| IngressError::Receive)
    }

    /// Admits, authorizes, and publishes one source record before
    /// acknowledging it.
    ///
    /// Keep this future supervised through settlement. The caller must stop
    /// consumption after an error and restart from the committed offset before
    /// processing another message for that partition.
    ///
    /// # Errors
    ///
    /// Leaves the delivery unsettled for retryable Schema Registry failures,
    /// Gateway denial, unconfirmed publication, and acknowledgement failures.
    pub async fn dispatch(
        &self,
        delivery: SourceDelivery<'_>,
        catalogue: &PublicationCatalog,
        gate: &GolPublicationGate<
            impl crate::authorization::AuthorizationPort,
        >,
        publisher: &KafkaPublisher,
    ) -> Result<IngressOutcome, IngressError> {
        let parent = trace_context(delivery.0.headers());
        let span = tracing::info_span!(
            "vision.ingress.kafka",
            otel.kind = "consumer"
        );
        if let Err(error) = span.set_parent(parent) {
            tracing::debug!(error_type = %error, "ingress.trace.parent_unavailable");
        }
        self.dispatch_traced(delivery, catalogue, gate, publisher)
            .instrument(span)
            .await
    }

    async fn dispatch_traced(
        &self,
        delivery: SourceDelivery<'_>,
        catalogue: &PublicationCatalog,
        gate: &GolPublicationGate<
            impl crate::authorization::AuthorizationPort,
        >,
        publisher: &KafkaPublisher,
    ) -> Result<IngressOutcome, IngressError> {
        let occurred_at = Utc::now();
        let outcome = match self
            .decoder
            .commands(catalogue, &delivery.0, occurred_at)
            .await
        {
            Ok(commands) => {
                let published = commands.len();
                let mut outcome = IngressOutcome::Published(published);
                for command in commands {
                    if let Err(error) = publish_entry(
                        catalogue,
                        gate,
                        publisher,
                        command,
                        occurred_at,
                    )
                    .await
                    {
                        if !error.is_rejected_record() {
                            return Err(error);
                        }
                        tracing::warn!(error = %error, "ingress.delivery.retired");
                        outcome = IngressOutcome::Rejected;
                        break;
                    }
                }
                outcome
            },
            Err(error) if error.is_rejected_record() => {
                tracing::warn!(error = %error, "ingress.record.rejected");
                IngressOutcome::Rejected
            },
            Err(error) => return Err(error),
        };

        self.consumer
            .commit_message(&delivery.0, CommitMode::Async)
            .map_err(|_| IngressError::Commit)?;
        Ok(outcome)
    }
}

fn subscription_matches(
    current: &TopicPartitionList,
    topics: &BTreeSet<&str>,
) -> bool {
    current.count() == topics.len() &&
        current
            .elements()
            .iter()
            .all(|partition| topics.contains(partition.topic()))
}

/// Repeats only admission, before acquiring any publication permit.
async fn retry_entry_admission<T, F>(
    delays: impl IntoIterator<Item = Duration>,
    mut authorize: impl FnMut() -> F,
) -> Result<T, GolError>
where
    F: std::future::Future<Output = Result<T, GolError>>,
{
    for delay in delays {
        match authorize().await {
            Err(GolError::Unavailable) => {
                tracing::warn!(event.name = "vision.ingress.admission.retry");
                tokio::time::sleep(delay).await;
            },
            result => return result,
        }
    }

    authorize().await
}

async fn publish_entry(
    catalogue: &PublicationCatalog,
    gate: &GolPublicationGate<impl crate::authorization::AuthorizationPort>,
    publisher: &KafkaPublisher,
    command: PipelineCommand,
    occurred_at: DateTime<Utc>,
) -> Result<(), IngressError> {
    let identity = command.identity();
    let route = catalogue
        .get(identity)
        .and_then(|publication| publication.step(command.step_id()))
        .ok_or(AdmissionError::CommandRouteMismatch)?;
    let target = route
        .parameters()
        .get("gol_transfer_symbol_key")
        .and_then(Value::as_str)
        .ok_or(GolError::Invalid)?;
    let scope = || {
        GolTransferScope::new(
            identity.tenant_id(),
            identity.pipeline_id(),
            identity.revision_id(),
            command.step_id(),
            command.storage_path().ok_or(GolError::Invalid)?,
            target,
        )
    };
    let recipient = scope()?;
    let token = command.admission().ok_or(GolError::Invalid)?;
    let admitted = retry_entry_admission(
        [Duration::from_millis(250), Duration::from_secs(1)],
        || async {
            gate.authorize_before_claim(
                scope()?,
                CommandAdmission::Admission(token),
            )
            .await
        },
    )
    .await?;
    let mut handoff = GolHandoff::new(&recipient, command.event_id());
    if let Some(input) =
        entry_input_digest(route, &command, gate.has_handoff_issuer())?
    {
        handoff = handoff.with_input_digest(input);
    }
    let command_id = command.event_id();
    let correlation_id = command.correlation_id();
    let destination = BrokerTarget::Command(command.resource_class());
    let released = gate
        .publish(&admitted, Some(handoff), |proof| async move {
            let proof = proof.ok_or(BrokerError::Encoding)?;
            let mut released = command;
            released.release(proof.as_str().to_owned())?;
            publisher
                .publish_scoped(
                    released.identity(),
                    destination,
                    command_id,
                    correlation_id,
                    &released,
                )
                .await?;
            Ok::<_, BrokerError>(released)
        })
        .await?;

    let lineage = AcceptedLineage::new(&released, occurred_at);
    gate.publish(&admitted, None, |_| async {
        publisher
            .publish_scoped(
                released.identity(),
                BrokerTarget::Lineage,
                lineage.event_id,
                correlation_id,
                &lineage,
            )
            .await
    })
    .await?;

    Ok(())
}

fn entry_input_digest(
    route: &StepRoute,
    command: &PipelineCommand,
    has_issuer: bool,
) -> Result<Option<CommandInputDigest>, IngressError> {
    let scientific = route.requires_scientific_entry_digest();
    if scientific && !has_issuer {
        return Err(GolError::Denied.into());
    }
    let native = route.capability_id().is_none() &&
        (matches!(route.kind(), StepKind::Forward | StepKind::Filter) ||
            (route.kind() == StepKind::Route &&
                route.routing() == Some(RoutingStrategy::Metadata)));
    if has_issuer && (scientific || native) {
        return Ok(Some(CommandInputDigest::calculate(command)?));
    }
    Ok(None)
}

#[derive(Serialize)]
pub(crate) struct AcceptedLineage<'a> {
    schema_version: u32,
    pub(crate) event_id: Uuid,
    correlation_id: Uuid,
    causation_id: Uuid,
    occurred_at: DateTime<Utc>,
    tenant_id: &'a str,
    entity_id: Option<&'a str>,
    pipeline: &'a str,
    command_id: Uuid,
    step: &'a str,
    step_type: StepKind,
    resource_class: ResourceClass,
    status: &'static str,
    attempt: u32,
    input_refs: Vec<Uuid>,
    output_refs: [Uuid; 0],
    trace_id: Option<Cow<'a, str>>,
    attributes: &'a Map<String, Value>,
}

impl<'a> AcceptedLineage<'a> {
    pub(crate) fn new(
        command: &'a PipelineCommand,
        occurred_at: DateTime<Utc>,
    ) -> Self {
        let context = tracing::Span::current().context();
        let span = context.span();
        let trace = span.span_context();
        let trace_id = if trace.is_valid() {
            Some(Cow::Owned(trace.trace_id().to_string()))
        } else {
            command
                .attributes()
                .get("trace_id")
                .and_then(Value::as_str)
                .map(Cow::Borrowed)
        };
        let command_id = command.event_id();
        Self {
            schema_version: 1,
            event_id: Uuid::new_v5(&command_id, b"lineage:accepted:0"),
            correlation_id: command.correlation_id(),
            causation_id: command_id,
            occurred_at,
            tenant_id: command.identity().tenant_id(),
            entity_id: command.entity_id(),
            pipeline: command.execution_identity(),
            command_id,
            step: command.step_id(),
            step_type: command.step_kind(),
            resource_class: command.resource_class(),
            status: "accepted",
            attempt: 0,
            input_refs: command.causation_id().into_iter().collect(),
            output_refs: [],
            trace_id,
            attributes: command.attributes(),
        }
    }
}

fn confluent_frame(bytes: &[u8]) -> Result<(u32, &[u8]), IngressError> {
    if bytes.len() > MAX_RECORD_BYTES {
        return Err(IngressError::Frame);
    }
    let Some((&0, rest)) = bytes.split_first() else {
        return Err(IngressError::Frame);
    };
    let (schema_id, datum) =
        rest.split_first_chunk::<4>().ok_or(IngressError::Frame)?;

    Ok((u32::from_be_bytes(*schema_id), datum))
}

fn source_hint(payload: &Map<String, Value>) -> Option<&str> {
    let observation =
        payload.get("observation").filter(|value| !value.is_null());
    if let Some(observation) = observation {
        return observation
            .pointer("/source/source_id")
            .and_then(Value::as_str);
    }

    payload.get("source").and_then(Value::as_str)
}

fn select_source<'a>(
    publication: &'a Publication,
    schemas: &TrustedSchemas,
    topic: &str,
    writer: &SchemaIdentity,
    hint: Option<&str>,
) -> Option<&'a str> {
    let pinned_hint = hint
        .and_then(|source| publication.source(source))
        .is_some_and(|route| route.source_schema().is_some());
    let mut matched = publication
        .sources()
        .filter(|(id, route)| {
            if route.topic() != topic {
                return false;
            }
            let Some(expected) = route.source_schema() else {
                return !pinned_hint &&
                    schemas.resolve(route).is_some_and(|mounted| {
                        writer.name == mounted.name
                    });
            };
            let structure = route.source_schema_structure().or_else(|| {
                let mounted = schemas.resolve(route)?.pinned.as_ref()?;
                Some(mounted.structure)
            });
            hint == Some(*id) &&
                writer.name == expected.fullname() &&
                writer.pinned.as_ref().is_some_and(|actual| {
                    actual.identity == *expected &&
                        Some(actual.structure) == structure
                })
        })
        .map(|(id, _)| id);
    let first = matched.next()?;
    if hint == Some(first) {
        return Some(first);
    }
    let Some(second) = matched.next() else {
        return Some(first);
    };
    if hint == Some(second) {
        return Some(second);
    }

    matched.find(|id| Some(*id) == hint)
}

fn avro_json(value: AvroValue) -> Result<Value, IngressError> {
    match value {
        AvroValue::TimestampMillis(millis) => {
            timestamp_json(DateTime::from_timestamp_millis(millis))
        },
        AvroValue::TimestampMicros(micros) => {
            timestamp_json(DateTime::from_timestamp_micros(micros))
        },
        AvroValue::TimestampNanos(nanos) => {
            timestamp_json(Some(DateTime::from_timestamp_nanos(nanos)))
        },
        AvroValue::Union(_, value) => avro_json(*value),
        AvroValue::Array(values) => values
            .into_iter()
            .map(avro_json)
            .collect::<Result<Vec<_>, _>>()
            .map(Value::Array),
        AvroValue::Record(fields) => avro_object(fields),
        AvroValue::Map(fields) => avro_object(fields),
        value => Value::try_from(value).map_err(|_| IngressError::Frame),
    }
}

fn avro_object(
    fields: impl IntoIterator<Item = (String, AvroValue)>,
) -> Result<Value, IngressError> {
    fields
        .into_iter()
        .map(|(key, value)| avro_json(value).map(|value| (key, value)))
        .collect::<Result<Map<_, _>, _>>()
        .map(Value::Object)
}

fn timestamp_json(
    value: Option<DateTime<Utc>>,
) -> Result<Value, IngressError> {
    value
        .map(|timestamp| {
            Value::String(
                timestamp.to_rfc3339_opts(SecondsFormat::AutoSi, false),
            )
        })
        .ok_or(IngressError::Frame)
}

#[cfg(test)]
#[path = "../../../tests/unit/ingress/kafka.rs"]
mod tests;

#[cfg(test)]
#[path = "../../../tests/unit/ingress/source_release.rs"]
mod source_release_tests;
