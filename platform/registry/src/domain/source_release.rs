//! Operator-approved shape of one versioned source capability release.

use anyhow::{Context, Result, ensure};
use apache_avro::Schema;
use apache_avro::schema::{RecordSchema, ResolvedSchema};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::domain::source_schema::{
    SOURCE_SCHEMA_DOCUMENT_FIELD, SOURCE_SCHEMA_FIELD, SourceSchema,
    has_compiled_projection, valid_sha256,
};

/// Validated source artifact and its host-owned Avro ingestion contract.
///
/// This value carries no tenant approval or activation. Registry must verify
/// the exact immutable capability release and activation before projecting it
/// into a pipeline definition.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(try_from = "SourceReleaseWire")]
pub struct SourceRelease {
    artifact_sha256: String,
    schema_path: String,
    parser: String,
    source_kind: String,
    avro_json: String,
    #[serde(skip_serializing)]
    source_schema: SourceSchema,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SourceReleaseWire {
    artifact_sha256: String,
    schema_path: String,
    parser: String,
    source_kind: String,
    avro_json: String,
}

impl TryFrom<SourceReleaseWire> for SourceRelease {
    type Error = anyhow::Error;

    fn try_from(wire: SourceReleaseWire) -> Result<Self> {
        ensure!(
            valid_sha256(&wire.artifact_sha256),
            "Invalid source artifact digest"
        );
        ensure!(
            valid_schema_path(&wire.schema_path) &&
                !wire.source_kind.is_empty() &&
                wire.source_kind.len() <= 64 &&
                wire.source_kind.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
                }) &&
                matches!(
                    wire.parser.as_str(),
                    "csv" |
                        "tsv" |
                        "json" |
                        "ndjson" |
                        "jsonl" |
                        "text" |
                        "sensor_json" |
                        "image" |
                        "audio" |
                        "video" |
                        "document" |
                        "binary" |
                        "metadata" |
                        "passthrough"
                ),
            "Invalid source parser, kind, or schema locator"
        );
        let (source_schema, schema) =
            SourceSchema::compile_avro(&wire.avro_json)?;
        validate_envelope(&schema, &wire.parser)?;
        Ok(Self {
            artifact_sha256: wire.artifact_sha256,
            schema_path: wire.schema_path,
            parser: wire.parser,
            source_kind: wire.source_kind,
            avro_json: wire.avro_json,
            source_schema,
        })
    }
}

impl SourceRelease {
    /// Returns the approved collector artifact digest.
    pub fn artifact_sha256(&self) -> &str {
        &self.artifact_sha256
    }

    /// Returns the release's logical Avro schema locator.
    pub fn schema_path(&self) -> &str {
        &self.schema_path
    }

    /// Returns the approved Intake host parser identifier.
    pub fn parser(&self) -> &str {
        &self.parser
    }

    /// Returns the release's source class in observation provenance.
    pub fn source_kind(&self) -> &str {
        &self.source_kind
    }

    /// Returns the self-contained Avro document approved for this release.
    pub fn avro_json(&self) -> &str {
        &self.avro_json
    }

    /// Returns the schema identity independently of the executable artifact.
    pub fn source_schema(&self) -> &SourceSchema {
        &self.source_schema
    }

    /// Verifies that an authored source uses the release's exact host
    /// contract.
    ///
    /// # Errors
    ///
    /// Rejects differing parser, source kind or schema locator, and any
    /// attempted authoring of Registry-owned projection fields.
    pub fn validate_source(&self, source: &Value) -> Result<()> {
        ensure!(
            source.get("schema_path").and_then(Value::as_str) ==
                Some(self.schema_path()) &&
                source.get("parser").and_then(Value::as_str) ==
                    Some(self.parser()) &&
                source.get("source_kind").and_then(Value::as_str) ==
                    Some(self.source_kind()) &&
                !has_compiled_projection(source),
            "Source definition does not match the approved release"
        );
        Ok(())
    }

    /// Projects this release after Registry has verified the tenant
    /// activation.
    ///
    /// # Errors
    ///
    /// Returns an error if the authored source differs from the release or the
    /// verified schema identity cannot be serialized.
    pub fn compile_source(&self, source: &mut Value) -> Result<()> {
        self.validate_source(source)?;
        let source = source
            .as_object_mut()
            .context("Invalid source definition")?;
        source.insert(
            SOURCE_SCHEMA_FIELD.to_owned(),
            serde_json::to_value(self.source_schema())?,
        );
        source.insert(
            SOURCE_SCHEMA_DOCUMENT_FIELD.to_owned(),
            Value::String(self.avro_json.clone()),
        );
        Ok(())
    }
}

/// Intake writes the envelope by field name. Avro silently drops fields
/// absent from the writer, even if they are mandatory for Vision admission.
fn validate_envelope(schema: &Schema, parser: &str) -> Result<()> {
    let Schema::Record(root) = schema else {
        anyhow::bail!("Source release schema requires a record");
    };
    let resolved = ResolvedSchema::try_from(schema)?;
    let writer = EnvelopeRecord {
        record: root,
        resolved: &resolved,
    };
    writer.child("authz")?.validate_authorization()?;
    if root.lookup.contains_key("observation") {
        return writer.child("observation")?.validate_observation();
    }

    // Only inline parsers can use Vision's legacy path. Reference-only
    // records need the full payload identity before any bytes are fetched.
    ensure!(
        matches!(
            parser,
            "csv" |
                "tsv" |
                "json" |
                "ndjson" |
                "jsonl" |
                "text" |
                "sensor_json"
        ),
        "Reference source requires an observation payload"
    );
    writer.strings(&["id", "source", "storage_path"])
}

struct EnvelopeRecord<'a> {
    record: &'a RecordSchema,
    resolved: &'a ResolvedSchema<'a>,
}

impl<'a> EnvelopeRecord<'a> {
    fn resolve(&self, schema: &'a Schema) -> Result<&'a Schema> {
        let schema = match schema {
            Schema::Union(union) => match union.variants() {
                [value] | [Schema::Null, value] | [value, Schema::Null] => {
                    value
                },
                _ => anyhow::bail!("Ambiguous ingestion envelope union"),
            },
            other => other,
        };
        if let Schema::Ref { name } = schema {
            let name = name.fully_qualified_name(&self.record.name.namespace);
            return self
                .resolved
                .get_names()
                .get(&name)
                .copied()
                .context("Unknown ingestion envelope reference");
        }
        Ok(schema)
    }

    fn field(&self, name: &str) -> Result<&'a Schema> {
        let field = self
            .record
            .lookup
            .get(name)
            .and_then(|index| self.record.fields.get(*index))
            .filter(|field| field.name == name)
            .with_context(|| {
                format!("Missing ingestion envelope field {name}")
            })?;
        self.resolve(&field.schema)
    }

    fn child(&self, name: &str) -> Result<Self> {
        let Schema::Record(record) = self.field(name)? else {
            anyhow::bail!("Expected ingestion record {name}");
        };
        Ok(Self {
            record,
            resolved: self.resolved,
        })
    }

    fn strings(&self, names: &[&str]) -> Result<()> {
        for name in names {
            ensure!(
                matches!(self.field(name)?, Schema::String),
                "Expected ingestion string {name}"
            );
        }
        Ok(())
    }

    fn validate_authorization(&self) -> Result<()> {
        self.strings(&[
            "tenant",
            "source_principal",
            "execution_identity",
            "authentication_provenance",
            "delegation_id",
            "requested_permission",
            "requested_resource",
            "gol_admission",
        ])?;
        let Schema::Array(tuples) = self.field("tuples")? else {
            anyhow::bail!("Expected ingestion authorization tuples");
        };
        let Schema::Record(record) = self.resolve(&tuples.items)? else {
            anyhow::bail!("Expected ingestion tuple record");
        };
        Self {
            record,
            resolved: self.resolved,
        }
        .strings(&["resource", "relation", "subject"])
    }

    fn validate_observation(&self) -> Result<()> {
        self.strings(&["observation_id"])?;
        ensure!(
            matches!(
                self.field("input_type")?,
                Schema::String | Schema::Enum(_)
            ),
            "Invalid observation input type"
        );
        for name in ["event_time", "ingestion_time"] {
            ensure!(
                matches!(
                    self.field(name)?,
                    Schema::Long | Schema::TimestampMillis
                ),
                "Expected millisecond timestamp for {name}"
            );
        }
        self.child("source")?.strings(&[
            "source_id",
            "source_kind",
            "bucket",
            "object_key",
        ])?;
        self.child("lineage")?.strings(&[
            "ingestion_id",
            "source_event_id",
            "correlation_id",
            "schema_version",
            "idempotency_key",
        ])?;
        let payload = self.child("payload")?;
        payload.strings(&[
            "uri",
            "media_type",
            "content_hash",
            "hash_algorithm",
        ])?;
        ensure!(
            matches!(payload.field("size_bytes")?, Schema::Long),
            "Expected observation payload size in bytes"
        );
        Ok(())
    }
}

fn valid_schema_path(path: &str) -> bool {
    path.len() <= 256 &&
        matches!(path.rsplit_once('.'), Some((_, "avsc"))) &&
        path.split('/').all(|segment| {
            !matches!(segment, "" | "." | "..") &&
                segment.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() ||
                        matches!(byte, b'.' | b'_' | b'-')
                })
        })
}

#[cfg(test)]
#[path = "../../tests/unit/source_release.rs"]
mod tests;
