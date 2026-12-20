//! Kafka producer with dynamic schema resolution and Avro encoding.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::PathBuf;
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail};
use async_trait::async_trait;
use rdkafka::config::ClientConfig;
use rdkafka::message::{Header, OwnedHeaders};
use rdkafka::producer::{FutureProducer, FutureRecord};
use schema_registry_converter::async_impl::avro::AvroEncoder;
use schema_registry_converter::async_impl::schema_registry::{
    SrSettings, post_schema,
};
use schema_registry_converter::error::SRCError;
use schema_registry_converter::schema_registry_common::{
    SchemaType, SubjectNameStrategy, SuppliedSchema,
};
use serde::de::DeserializeOwned;
use serde::ser::Error as _;
use serde::{Serialize, Serializer};

use crate::domain::ports::{
    EventProducer, InvalidRecord, PipelineIdentity, PublishedAvro,
};
use crate::telemetry::current_w3c_carrier;

#[path = "source_writer.rs"]
mod source_writer;
use source_writer::SourceWriters;

#[cfg(test)]
#[path = "producer_source_release_tests.rs"]
mod source_release_tests;

/// Maps filenames, full names, or paths to schema subject names.
pub struct KafkaProducerAdapter {
    delivery: galadril_ingestion_delivery::DeliveryKey,
    producer: FutureProducer,
    encoder: AvroEncoder<'static>,
    resolution_cache: HashMap<String, String>,
    source_writers: SourceWriters,
}

struct RegisteredInfo {
    content: String,
    dependencies: Vec<String>,
}

#[derive(Debug)]
struct SchemaDescriptor {
    path: PathBuf,
    content: String,
    fullname: String,
    dependencies: Vec<String>,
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

        let sr_settings =
            SrSettings::new_builder(registry_url.to_string()).build()?;
        let resolution_cache =
            Self::compile_and_register_schemas(&sr_settings, raw_schemas)
                .await?;
        let encoder = AvroEncoder::new(sr_settings.clone());

        tracing::info!(
            event.name = "kafka.producer.ready",
            ?brokers,
            schema_cache_size = resolution_cache.len(),
            "kafka producer ready"
        );

        Ok(Self {
            delivery,
            producer,
            encoder,
            resolution_cache,
            source_writers: SourceWriters::new(sr_settings),
        })
    }

    /// Registers self-contained Avro schemas in dependency order.
    /// A registration ID confirms success. Encoding resolves schemas by
    /// subject.
    async fn compile_and_register_schemas(
        sr_settings: &SrSettings,
        raw_schemas: Vec<(PathBuf, String)>,
    ) -> Result<HashMap<String, String>> {
        let registration_plan = schema_registration_plan(raw_schemas)?;
        let mut cache = HashMap::with_capacity(registration_plan.len() * 3);
        let mut registered_schemas: HashMap<String, RegisteredInfo> =
            HashMap::with_capacity(registration_plan.len());

        for descriptor in registration_plan {
            let mut compilation_context = Vec::new();
            let mut included = HashSet::new();
            for dependency in &descriptor.dependencies {
                append_compilation_dependency(
                    dependency,
                    &registered_schemas,
                    &mut included,
                    &mut compilation_context,
                )?;
            }
            compilation_context.push(&descriptor.content);
            let parsed = apache_avro::Schema::parse_list(&compilation_context)
                .with_context(|| {
                    format!(
                        "failed compiling Avro schema {:?}",
                        descriptor.path
                    )
                })?;
            if !matches!(parsed.last(), Some(apache_avro::Schema::Record(_))) {
                bail!(
                    "avro root inside {:?} must be a record",
                    descriptor.path
                );
            }

            let registry_content = inline_registry_dependencies(
                &descriptor,
                &registered_schemas,
            )?;
            let registered = post_schema(
                sr_settings,
                descriptor.fullname.clone(),
                SuppliedSchema {
                    name: Some(descriptor.fullname.clone()),
                    schema_type: SchemaType::Avro,
                    schema: registry_content,
                    references: Vec::new(),
                    properties: None,
                    tags: None,
                },
            )
            .await
            .with_context(|| {
                format!("failed registering Avro schema {:?}", descriptor.path)
            })?;

            cache.insert(
                descriptor.fullname.clone(),
                descriptor.fullname.clone(),
            );
            for alias in schema_path_aliases(&descriptor.path) {
                if let Some(existing) = cache.get(&alias) &&
                    existing != &descriptor.fullname
                {
                    bail!("schema path alias '{alias}' is ambiguous");
                }
                cache.insert(alias, descriptor.fullname.clone());
            }
            tracing::info!(
                event.name = "schema.registry.registered",
                path = ?descriptor.path,
                fullname = %descriptor.fullname,
                dependencies = ?descriptor.dependencies,
                schema_id = registered.id,
                "schema registered and resolved"
            );
            let dependencies = descriptor.dependencies;
            registered_schemas.insert(
                descriptor.fullname,
                RegisteredInfo {
                    content: descriptor.content,
                    dependencies,
                },
            );
        }

        Ok(cache)
    }
}

fn schema_path_aliases(path: &std::path::Path) -> Vec<String> {
    let components: Vec<String> = path
        .components()
        .filter_map(|component| match component {
            std::path::Component::Normal(value) => {
                Some(value.to_string_lossy().into_owned())
            },
            _ => None,
        })
        .collect();
    let mut aliases = Vec::with_capacity(components.len());
    for index in 0..components.len() {
        if let Some(suffix) = components.get(index..) {
            aliases.push(suffix.join("/"));
        }
    }
    aliases
}

fn append_compilation_dependency<'a>(
    name: &str,
    registered: &'a HashMap<String, RegisteredInfo>,
    included: &mut HashSet<String>,
    context: &mut Vec<&'a str>,
) -> Result<()> {
    if !included.insert(name.to_string()) {
        return Ok(());
    }
    let info = registered.get(name).ok_or_else(|| {
        anyhow!("schema dependency {name} was not registered")
    })?;
    for dependency in &info.dependencies {
        append_compilation_dependency(
            dependency, registered, included, context,
        )?;
    }
    context.push(&info.content);
    Ok(())
}

fn inline_registry_dependencies(
    descriptor: &SchemaDescriptor,
    registered: &HashMap<String, RegisteredInfo>,
) -> Result<String> {
    let value: serde_json::Value = serde_json::from_str(&descriptor.content)
        .with_context(|| {
        format!("failed parsing Avro schema {:?}", descriptor.path)
    })?;
    let mut included = HashSet::new();
    let resolved = inline_registry_value(value, registered, &mut included)?;
    serde_json::to_string(&resolved)
        .context("failed serializing resolved Avro schema")
}

fn inline_registry_value(
    value: serde_json::Value,
    registered: &HashMap<String, RegisteredInfo>,
    included: &mut HashSet<String>,
) -> Result<serde_json::Value> {
    match value {
        serde_json::Value::String(name) => {
            let Some(info) = registered.get(&name) else {
                return Ok(serde_json::Value::String(name));
            };
            if !included.insert(name.clone()) {
                return Ok(serde_json::Value::String(name));
            }
            let dependency = serde_json::from_str(&info.content)
                .with_context(|| {
                    format!("failed parsing dependency {name}")
                })?;
            inline_registry_value(dependency, registered, included)
        },
        serde_json::Value::Array(values) => values
            .into_iter()
            .map(|item| inline_registry_value(item, registered, included))
            .collect::<Result<Vec<_>>>()
            .map(serde_json::Value::Array),
        serde_json::Value::Object(values) => values
            .into_iter()
            .map(|(key, item)| {
                inline_registry_value(item, registered, included)
                    .map(|resolved| (key, resolved))
            })
            .collect::<Result<serde_json::Map<_, _>>>()
            .map(serde_json::Value::Object),
        scalar => Ok(scalar),
    }
}

fn schema_registration_plan(
    raw_schemas: Vec<(PathBuf, String)>,
) -> Result<Vec<SchemaDescriptor>> {
    let mut parsed = Vec::with_capacity(raw_schemas.len());
    let mut root_names = HashSet::with_capacity(raw_schemas.len());
    for (path, content) in raw_schemas {
        let value: serde_json::Value = parse_json(&content, &path)?;
        let object = value.as_object().ok_or_else(|| {
            anyhow!("Avro schema {:?} must be an object", path)
        })?;
        if object.get("type").and_then(serde_json::Value::as_str) !=
            Some("record")
        {
            bail!("avro root inside {:?} must be a record", path);
        }
        let name = required_string(object.get("name"), "name", &path)?;
        let namespace =
            required_string(object.get("namespace"), "namespace", &path)?;
        let fullname = format!("{namespace}.{name}");
        if !root_names.insert(fullname.clone()) {
            bail!("duplicate Avro root name {fullname}");
        }
        parsed.push((path, content, value, fullname));
    }

    let mut descriptors = Vec::with_capacity(parsed.len());
    for (path, content, value, fullname) in parsed {
        let mut referenced_names = BTreeSet::new();
        collect_fullname_references(&value, &mut referenced_names);
        referenced_names.remove(&fullname);
        for reference in &referenced_names {
            if !root_names.contains(reference) {
                bail!("schema {:?} references missing root {reference}", path);
            }
        }
        descriptors.push(SchemaDescriptor {
            path,
            content,
            fullname,
            dependencies: referenced_names.into_iter().collect(),
        });
    }

    descriptors
        .sort_unstable_by(|left, right| left.fullname.cmp(&right.fullname));
    let mut ordered = Vec::with_capacity(descriptors.len());
    let mut registered = HashSet::with_capacity(descriptors.len());
    while !descriptors.is_empty() {
        let candidate = descriptors.iter().position(|descriptor| {
            descriptor
                .dependencies
                .iter()
                .all(|name| registered.contains(name))
        });
        let Some(index) = candidate else {
            let names: Vec<&str> = descriptors
                .iter()
                .map(|descriptor| descriptor.fullname.as_str())
                .collect();
            bail!("circular Avro schema dependencies: {names:?}");
        };
        let descriptor = descriptors.remove(index);
        registered.insert(descriptor.fullname.clone());
        ordered.push(descriptor);
    }
    Ok(ordered)
}

fn parse_json<T: DeserializeOwned>(
    content: &str,
    path: &PathBuf,
) -> Result<T> {
    serde_json::from_str(content)
        .with_context(|| format!("failed parsing Avro JSON at {path:?}"))
}

fn required_string<'a>(
    value: Option<&'a serde_json::Value>,
    field: &str,
    path: &PathBuf,
) -> Result<&'a str> {
    value
        .and_then(serde_json::Value::as_str)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| {
            anyhow!("Avro schema {:?} requires string field '{field}'", path)
        })
}

fn collect_fullname_references(
    value: &serde_json::Value,
    references: &mut BTreeSet<String>,
) {
    match value {
        serde_json::Value::String(candidate)
            if is_record_fullname(candidate) =>
        {
            references.insert(candidate.clone());
        },
        serde_json::Value::Array(items) => {
            for item in items {
                collect_fullname_references(item, references);
            }
        },
        serde_json::Value::Object(object) => {
            for value in object.values() {
                collect_fullname_references(value, references);
            }
        },
        _ => {},
    }
}

fn is_record_fullname(value: &str) -> bool {
    value
        .strip_prefix("com.galadril.")
        .and_then(|suffix| suffix.rsplit('.').next())
        .and_then(|name| name.chars().next())
        .is_some_and(char::is_uppercase)
}

/// Serializes a JSON record to Avro without serde_json's private number tags.
/// JSON integers must fit Avro's signed `long`; fractional evidence uses
/// `double`.
struct AvroJson<'a>(&'a serde_json::Value);

impl Serialize for AvroJson<'_> {
    fn serialize<S: Serializer>(
        &self,
        serializer: S,
    ) -> std::result::Result<S::Ok, S::Error> {
        match self.0 {
            serde_json::Value::Null => serializer.serialize_unit(),
            serde_json::Value::Bool(value) => {
                serializer.serialize_bool(*value)
            },
            serde_json::Value::String(value) => {
                serializer.serialize_str(value)
            },
            serde_json::Value::Number(value) => {
                if let Some(integer) = value.as_i64() {
                    return serializer.serialize_i64(integer);
                }
                if value.is_f64() &&
                    let Some(fractional) = value.as_f64()
                {
                    return serializer.serialize_f64(fractional);
                }
                Err(S::Error::custom(
                    "JSON number is outside the Avro numeric range",
                ))
            },
            serde_json::Value::Array(values) => {
                serializer.collect_seq(values.iter().map(Self))
            },
            serde_json::Value::Object(values) => serializer.collect_map(
                values.iter().map(|(key, value)| (key, Self(value))),
            ),
        }
    }
}

fn avro_publication_error(error: &SRCError) -> anyhow::Error {
    // Registry errors can embed HTTP destinations, schema text or raw values.
    let reason = match error.error.as_str() {
        "Could not transform to apache_avro value" |
        "Failed to resolve" |
        "Could not get Avro bytes"
            if !error.retriable =>
        {
            return InvalidRecord.into();
        },
        "failed to parse Avro schema" => "intake.avro.schema_definition",
        name if name.starts_with("Supplied raw value ") => {
            "intake.avro.schema_definition"
        },
        name if name.starts_with("problem with reference ") => {
            "intake.avro.schema_reference"
        },
        name if name.starts_with("problem serializing ") => {
            "intake.avro.schema_reference"
        },
        _ if error.retriable => "intake.avro.registry_request",
        _ => "intake.avro.registry_response",
    };
    anyhow!(reason)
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
        let encoded = if let Some(reference) = schema_ref {
            let target_fullname = self
                .resolution_cache
                .get(reference)
                .map(AsRef::as_ref)
                .unwrap_or(reference);

            let strategy = SubjectNameStrategy::RecordNameStrategy(
                target_fullname.to_string(),
            );
            self.encoder
                .encode_struct(AvroJson(payload), &strategy)
                .await
                .map_err(|error| avro_publication_error(&error))?
        } else {
            serde_json::to_vec(payload)?
        };
        Ok(encoded)
    }

    async fn encode_versioned(
        &self,
        _topic: &str,
        schema: &PublishedAvro,
        _key: &str,
        payload: &serde_json::Value,
        _identity: &PipelineIdentity,
    ) -> Result<Vec<u8>> {
        self.source_writers.encode(schema, payload).await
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
    use std::collections::{HashMap, HashSet};
    use std::fs;
    use std::path::PathBuf;
    use std::sync::Mutex;

    use super::*;

    type PublishedCall = (String, Option<String>, String, serde_json::Value);
    type PublishedCalls = Vec<PublishedCall>;

    #[test]
    fn bundled_schemas_resolve_with_registry_reference_semantics() -> Result<()>
    {
        let schema_dir = bundled_schema_dir()?;
        let mut schema_paths = Vec::new();
        for entry in fs::read_dir(&schema_dir)? {
            let entry = entry?;
            let path = entry.path();
            if path
                .extension()
                .is_some_and(|extension| extension == "avsc")
            {
                schema_paths.push(path);
            }
        }
        schema_paths.sort();
        let mut pending = Vec::new();
        for path in schema_paths {
            let content = fs::read_to_string(&path)?;
            pending.push((path, content));
        }
        pending.reverse();
        let plan = schema_registration_plan(pending)?;
        let mut compiled = HashMap::new();
        for descriptor in &plan {
            let mut context = Vec::new();
            let mut included = HashSet::new();
            for dependency in &descriptor.dependencies {
                append_compilation_dependency(
                    dependency,
                    &compiled,
                    &mut included,
                    &mut context,
                )?;
            }
            context.push(&descriptor.content);
            apache_avro::Schema::parse_list(&context)?;
            compiled.insert(
                descriptor.fullname.clone(),
                RegisteredInfo {
                    content: descriptor.content.clone(),
                    dependencies: descriptor.dependencies.clone(),
                },
            );
        }
        let positions: HashMap<&str, usize> = plan
            .iter()
            .enumerate()
            .map(|(index, descriptor)| (descriptor.fullname.as_str(), index))
            .collect();

        let get_pos = |key: &str| -> Result<usize> {
            positions
                .get(key)
                .copied()
                .ok_or_else(|| anyhow::anyhow!("Schema '{key}' not found",))
        };

        let authz = get_pos("com.galadril.auth.Authz")?;
        let observation =
            get_pos("com.galadril.observation.ObservationContext")?;
        let manifest = get_pos("com.galadril.ingest.IngestionManifest")?;
        let video = get_pos("com.galadril.raw.Video")?;
        let sensor = get_pos("com.galadril.raw.Sensor")?;

        assert!(authz < manifest);
        assert!(observation < manifest);
        assert!(authz < video);
        assert!(observation < sensor);

        Ok(())
    }

    #[test]
    fn authored_text_observation_resolves_against_the_registry_schema()
    -> Result<()> {
        use crate::application::layers::{enrich_record, observation_ids};
        use crate::application::parser::{ParseContext, parse_content};
        use crate::application::router::ResolvedRoute;
        use crate::domain::models::FileEvent;
        use crate::telemetry::TraceMetadata;

        let schema_dir = bundled_schema_dir()?;
        let schemas = ["authz.avsc", "observation_context.avsc", "text.avsc"]
            .into_iter()
            .map(|name| -> Result<_> {
                let path = schema_dir.join(name);
                let content = fs::read_to_string(&path)?;
                Ok((path, content))
            })
            .collect::<Result<Vec<_>>>()?;
        let plan = schema_registration_plan(schemas)?;
        let mut registered = HashMap::new();
        let mut text_schema = None;
        for descriptor in plan {
            if descriptor.fullname == "com.galadril.raw.Text" {
                text_schema = Some(apache_avro::Schema::parse_str(
                    &inline_registry_dependencies(&descriptor, &registered)?,
                )?);
            }
            registered.insert(
                descriptor.fullname,
                RegisteredInfo {
                    content: descriptor.content,
                    dependencies: descriptor.dependencies,
                },
            );
        }
        let schema = text_schema.context("The Text schema is required")?;

        let event = FileEvent {
            bucket: "lake".to_owned(),
            key: "debug_tenant/raw/default/nonce/e2e-record.txt".to_owned(),
            size: 44,
            e_tag: "fixture-etag".to_owned(),
            content_type: "text/plain".to_owned(),
            event_name: "s3:ObjectCreated:Copy".to_owned(),
            received_at: chrono::Utc::now(),
        };
        let route = ResolvedRoute {
            identity: PipelineIdentity::new(
                "debug_tenant",
                "cpu-proof",
                "revision",
            )?,
            source_id: "e2e_text".to_owned(),
            topic: "e2e.raw".to_owned(),
            schema_path: Some("schemas/avro/text.avsc".to_owned()),
            published_schema: None,
            parser: "text".to_owned(),
            source_kind: "e2e_fixture".to_owned(),
            sensor_id: None,
            sensor_type: None,
            device_id: None,
        };
        let mut records = parse_content(
            "text",
            b"public fixture input",
            &ParseContext {
                key: &event.key,
                bucket: &event.bucket,
                media_type: &event.content_type,
            },
        )?;
        let [record] = records.as_mut_slice() else {
            bail!("The Text parser must emit a single observation");
        };
        enrich_record(
            record,
            &event,
            &route,
            &observation_ids(&event),
            &TraceMetadata::default(),
            0,
            &"a".repeat(64),
        )?;
        let raw_resource = format!("raw:{}", event.key);
        let object = record
            .as_object_mut()
            .context("The observation must be an object")?;
        object.insert("authz".to_owned(), serde_json::json!({
            "tenant": "debug_tenant",
            "tuples": [{"resource": raw_resource, "relation": "parent", "subject": "tenant:debug_tenant"}],
            "source_principal": "service:intake",
            "execution_identity": "service:intake",
            "initiating_actor": "fixture-user",
            "authentication_provenance": "fixture-issuer",
            "delegation_id": "fixture-delegation",
            "gol_admission": "fixture-handle",
            "requested_permission": "materialize",
            "requested_resource": raw_resource,
        }));
        let avro =
            apache_avro::to_value(AvroJson(record))?.resolve(&schema)?;
        let body = apache_avro::to_avro_datum(&schema, avro)?;
        let decoded =
            apache_avro::from_avro_datum(&schema, &mut body.as_slice(), None)?;
        let apache_avro::types::Value::Record(fields) = decoded else {
            bail!("The Text schema must decode a record");
        };
        let timestamp = apache_avro::types::Value::TimestampMillis(
            event.received_at.timestamp_millis(),
        );
        assert!(
            fields
                .iter()
                .any(|(key, value)| key == "timestamp" && *value == timestamp)
        );
        Ok(())
    }

    #[test]
    fn avro_json_preserves_nested_integers_and_floating_evidence() -> Result<()>
    {
        use apache_avro::types::Value as AvroValue;

        let evidence =
            serde_json::json!({"values": [7, i64::MIN, i64::MAX, 0.875]});
        assert_eq!(
            apache_avro::to_value(AvroJson(&evidence))?,
            AvroValue::Map(HashMap::from([(
                "values".to_owned(),
                AvroValue::Array(vec![
                    AvroValue::Long(7),
                    AvroValue::Long(i64::MIN),
                    AvroValue::Long(i64::MAX),
                    AvroValue::Double(0.875),
                ])
            ),]))
        );
        assert!(
            apache_avro::to_value(AvroJson(&serde_json::json!(u64::MAX)))
                .is_err()
        );
        Ok(())
    }

    fn bundled_schema_dir() -> Result<PathBuf> {
        let mut candidates = vec![
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../../schemas/avro"),
        ];
        if let (Ok(test_srcdir), Ok(test_workspace)) = (
            std::env::var("TEST_SRCDIR"),
            std::env::var("TEST_WORKSPACE"),
        ) {
            candidates.push(
                PathBuf::from(test_srcdir)
                    .join(test_workspace)
                    .join("schemas/avro"),
            );
        }
        if let (Ok(runfiles_dir), Ok(test_workspace)) = (
            std::env::var("RUNFILES_DIR"),
            std::env::var("TEST_WORKSPACE"),
        ) {
            candidates.push(
                PathBuf::from(runfiles_dir)
                    .join(test_workspace)
                    .join("schemas/avro"),
            );
        }

        candidates
            .iter()
            .find(|path| path.is_dir())
            .cloned()
            .ok_or_else(|| {
                anyhow!(
                    "bundled Avro schema directory is absent; checked {candidates:?}"
                )
            })
    }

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

    #[test]
    fn dependency_plan_does_not_depend_on_filenames() -> Result<()> {
        let schemas = vec![
            (
                PathBuf::from("first.avsc"),
                r#"{"type":"record","name":"Child","namespace":"com.galadril.test","fields":[{"name":"parent","type":"com.galadril.test.Parent"}]}"#.to_string(),
            ),
            (
                PathBuf::from("last.avsc"),
                r#"{"type":"record","name":"Parent","namespace":"com.galadril.test","fields":[]}"#.to_string(),
            ),
        ];
        let plan = schema_registration_plan(schemas)?;
        let [parent, child] = plan.as_slice() else {
            anyhow::bail!("Expected parent and child registration entries");
        };
        assert_eq!(parent.fullname, "com.galadril.test.Parent");
        assert_eq!(child.fullname, "com.galadril.test.Child");
        Ok(())
    }

    #[test]
    fn cross_namespace_dependencies_are_inlined_for_avro_clients() -> Result<()>
    {
        let schemas = vec![
            (
                PathBuf::from("child.avsc"),
                r#"{"type":"record","name":"Child","namespace":"com.galadril.child","fields":[]}"#.to_string(),
            ),
            (
                PathBuf::from("parent.avsc"),
                r#"{"type":"record","name":"Parent","namespace":"com.galadril.parent","fields":[{"name":"child","type":"com.galadril.child.Child"}]}"#.to_string(),
            ),
        ];
        let plan = schema_registration_plan(schemas)?;
        let child = plan
            .first()
            .ok_or_else(|| anyhow!("child schema is missing"))?;
        let parent = plan
            .get(1)
            .ok_or_else(|| anyhow!("parent schema is missing"))?;
        let registered = HashMap::from([(
            child.fullname.clone(),
            RegisteredInfo {
                content: child.content.clone(),
                dependencies: child.dependencies.clone(),
            },
        )]);

        let resolved = inline_registry_dependencies(parent, &registered)?;
        let parsed = apache_avro::Schema::parse_str(&resolved)?;

        assert!(matches!(parsed, apache_avro::Schema::Record(_)));
        assert!(resolved.contains(r#""namespace":"com.galadril.child""#));
        Ok(())
    }

    #[test]
    fn absolute_bundle_paths_resolve_documented_schema_aliases() {
        assert_eq!(
            schema_path_aliases(std::path::Path::new(
                "/schemas/avro/text.avsc"
            )),
            ["schemas/avro/text.avsc", "avro/text.avsc", "text.avsc",]
        );
    }

    #[tokio::test]
    async fn a_registry_registration_id_is_sufficient_to_resolve_schema_aliases()
    -> Result<()> {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let settings = SrSettings::new_builder(format!(
            "http://{}",
            listener.local_addr()?
        ))
        .build()?;
        let server = tokio::spawn(async move {
            let (mut client, _) = listener.accept().await?;
            let mut request = Vec::new();
            let mut buffer = [0; 1024];
            while !request.windows(4).any(|window| window == b"\r\n\r\n") {
                let count = client.read(&mut buffer).await?;
                anyhow::ensure!(
                    count > 0,
                    "Registry client closed before sending headers"
                );
                request.extend_from_slice(
                    buffer.get(..count).context("invalid read size")?,
                );
            }
            anyhow::ensure!(
                request.starts_with(
                    b"POST /subjects/com.galadril.test.Sample/versions "
                ),
                "unexpected schema registration endpoint"
            );
            client.write_all(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 9\r\nConnection: close\r\n\r\n{\"id\":41}",
            ).await?;
            client.shutdown().await?;
            Ok::<(), anyhow::Error>(())
        });

        let aliases = tokio::time::timeout(
            Duration::from_secs(8),
            KafkaProducerAdapter::compile_and_register_schemas(
                &settings,
                vec![(
                    PathBuf::from("schemas/sample.avsc"),
                    r#"{"type":"record","name":"Sample","namespace":"com.galadril.test","fields":[]}"#.to_owned(),
                )],
            ),
        ).await??;

        assert_eq!(
            aliases.get("sample.avsc").map(String::as_str),
            Some("com.galadril.test.Sample")
        );
        server.await??;
        Ok(())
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

    #[tokio::test]
    async fn test_compile_and_register_schemas_fails_on_missing_reference() {
        let sr_settings =
            SrSettings::new_builder("http://localhost:8081".to_string())
                .build();
        assert!(sr_settings.is_ok());
        let Ok(sr_settings) = sr_settings else {
            return;
        };

        let raw_schemas = vec![(
            PathBuf::from("audio.avsc"),
            r#"{
                "type": "record",
                "name": "Audio",
                "namespace": "com.galadril.raw",
                "fields": [{
                    "name": "authz",
                    "type": "com.galadril.auth.UnknownType"
                }]
            }"#
            .to_string(),
        )];

        let result = KafkaProducerAdapter::compile_and_register_schemas(
            &sr_settings,
            raw_schemas,
        )
        .await;

        assert!(result.is_err());
        if let Err(err) = result {
            let err = err.to_string();
            assert!(err.contains("references missing root"));
        }
    }

    #[tokio::test]
    async fn test_compile_and_register_schemas_fails_on_non_record_root() {
        let sr_settings =
            SrSettings::new_builder("http://localhost:8081".to_string())
                .build();
        assert!(sr_settings.is_ok());
        let Ok(sr_settings) = sr_settings else {
            return;
        };

        let raw_schemas = vec![(
            PathBuf::from("enum.avsc"),
            r#"{
                "type": "enum",
                "name": "Status",
                "symbols": ["ACTIVE", "INACTIVE"]
            }"#
            .to_string(),
        )];

        let result = KafkaProducerAdapter::compile_and_register_schemas(
            &sr_settings,
            raw_schemas,
        )
        .await;

        assert!(result.is_err());
        if let Err(err) = result {
            let err = err.to_string();
            assert!(err.contains("avro root inside"));
            assert!(err.contains("must be a record"));
        }
    }
}
