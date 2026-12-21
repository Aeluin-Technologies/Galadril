//! Immutable source writers and bundled Avro schemas.

mod source_writer;

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::PathBuf;

use anyhow::{Context, Result, anyhow, bail};
use async_trait::async_trait;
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

use self::source_writer::SourceWriters;
use crate::application::FrameEncoder;
use crate::application::router::ResolvedRoute;
use crate::domain::ports::{InvalidRecord, PublishedAvro};

/// Schema Registry writer cache with no broker transport or signing key.
pub struct SchemaCodec {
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

impl SchemaCodec {
    /// Resolve bundled schemas and open the immutable publication cache.
    ///
    /// # Errors
    ///
    /// Returns configuration, compilation and registration errors.
    pub async fn new(
        registry_url: &str,
        raw_schemas: Vec<(PathBuf, String)>,
    ) -> Result<Self> {
        let client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none());
        let sr_settings = SrSettings::new_builder(registry_url.to_string())
            .build_with(client)?;
        let resolution_cache =
            Self::compile_and_register_schemas(&sr_settings, raw_schemas)
                .await?;
        Ok(Self {
            encoder: AvroEncoder::new(sr_settings.clone()),
            resolution_cache,
            source_writers: SourceWriters::new(sr_settings),
        })
    }

    /// Number of names and aliases available after bundle registration.
    pub fn registered_names(&self) -> usize {
        self.resolution_cache.len()
    }

    /// Encode against the exact document selected by Registry.
    ///
    /// # Errors
    ///
    /// Fails for a missing or inconsistent writer or incompatible record.
    pub async fn versioned(
        &self,
        schema: &PublishedAvro,
        payload: &serde_json::Value,
    ) -> Result<Vec<u8>> {
        self.source_writers.encode(schema, payload).await
    }

    /// Resolve a bundled schema or retain the legacy JSON projection.
    ///
    /// # Errors
    ///
    /// Fails when schema lookup or serialization fails.
    pub async fn bundled(
        &self,
        schema_ref: Option<&str>,
        payload: &serde_json::Value,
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
impl FrameEncoder for SchemaCodec {
    async fn frame(
        &self,
        route: &ResolvedRoute,
        _key: &str,
        payload: &serde_json::Value,
    ) -> Result<Vec<u8>> {
        match &route.published_schema {
            Some(schema) => self.versioned(schema, payload).await,
            None => self.bundled(route.schema_path.as_deref(), payload).await,
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::{HashMap, HashSet};
    use std::fs;
    use std::path::PathBuf;
    use std::time::Duration;

    use super::*;
    use crate::domain::ports::PipelineIdentity;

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
                .join("../../../schemas/avro"),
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
            SchemaCodec::compile_and_register_schemas(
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

        let result = SchemaCodec::compile_and_register_schemas(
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

        let result = SchemaCodec::compile_and_register_schemas(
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

    #[tokio::test]
    async fn registry_cannot_redirect_a_writer_to_another_host() -> Result<()>
    {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;
        use tokio::time::timeout;

        let registry = TcpListener::bind("127.0.0.1:0").await?;
        let foreign = TcpListener::bind("127.0.0.1:0").await?;
        let redirect = format!(
            "HTTP/1.1 307 Temporary Redirect\r\nLocation: http://{}/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            foreign.local_addr()?
        );
        let endpoint = format!("http://{}", registry.local_addr()?);
        let schema = r#"{"type":"record","name":"Reading","namespace":"com.galadril.test","fields":[]}"#;
        let schemas = vec![(PathBuf::from("a.avsc"), schema.to_owned())];
        let client = SchemaCodec::new(&endpoint, schemas);
        let server = async {
            let (mut socket, _) = registry.accept().await?;
            let mut request = Vec::new();
            for _ in 0..2048 {
                request.push(socket.read_u8().await?);
                if request.ends_with(b"\r\n\r\n") {
                    break;
                }
            }
            let length = std::str::from_utf8(&request)?
                .lines()
                .filter_map(|line| line.split_once(':'))
                .find(|(name, _)| name.eq_ignore_ascii_case("content-length"))
                .context("missing size")?
                .1
                .trim()
                .parse::<usize>()?;
            anyhow::ensure!((1..=2048).contains(&length));
            socket.read_exact(&mut vec![0; length]).await?;
            socket.write_all(redirect.as_bytes()).await?;
            socket.shutdown().await?;
            Ok::<_, anyhow::Error>(())
        };
        let outcome = async {
            tokio::select! {
                connected = foreign.accept() => {
                    connected?;
                    bail!("Unexpected connection to redirect");
                },
                result = client => {
                    anyhow::ensure!(result.is_err(), "Accepted redirect");
                },
            }
            Ok::<_, anyhow::Error>(())
        };
        let interaction = async { tokio::try_join!(server, outcome) };
        timeout(Duration::from_secs(8), interaction).await??;
        Ok(())
    }
}
