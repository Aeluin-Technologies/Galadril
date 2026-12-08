//! Domain structures for Galadril data ingest routing.

use chrono::{DateTime, Utc};
use galadril_registry::source_schema::SourceSchema;
use serde::Deserialize;

/// Notification wrapper received from object store records.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileEvent {
    /// Origin bucket.
    pub bucket: String,
    /// Key path inside bucket.
    pub key: String,
    /// Payload byte metric.
    pub size: i64,
    /// Storage-provided immutable object fingerprint.
    pub e_tag: String,
    /// Media type replaced by the finalized storage fact before routing.
    pub content_type: String,
    /// Original object-store event verb used for lineage replay.
    pub event_name: String,
    /// Timestamp of receipt.
    pub received_at: DateTime<Utc>,
}

/// Dynamic payload describing execution targets for tenants.
#[derive(Debug, Clone, Deserialize)]
pub struct PipelineConfig {
    /// Active inputs.
    pub sources: Vec<Source>,
}

/// Published source definition before Intake compiles its routing filters.
#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct Source {
    /// Target id.
    pub id: String,
    /// Ingestion topic destination.
    pub topic: String,
    /// Filter rule regex.
    pub match_pattern: String,
    /// Attached validation layout path.
    pub schema_path: Option<String>,
    /// Schema identity selected by an activated Registry source release.
    pub source_schema: Option<SourceSchema>,
    /// Self-contained Avro document from the same immutable release.
    pub source_schema_document: Option<String>,
    /// Target execution parser strategy.
    #[serde(default = "default_parser")]
    pub parser: String,
    /// Stable source class such as camera or telemetry gateway.
    #[serde(default = "default_source_kind")]
    pub source_kind: String,
    /// Optional physical sensor identifier.
    pub sensor_id: Option<String>,
    /// Optional physical sensor type.
    pub sensor_type: Option<String>,
    /// Optional capture device identifier.
    pub device_id: Option<String>,
    /// Optional raw upload group restriction.
    #[serde(default)]
    pub group_id: Option<String>,
    /// Allowed media types. An empty list accepts every media type.
    #[serde(default)]
    pub content_types: Vec<String>,
}

#[inline]
fn default_parser() -> String {
    "metadata".to_string()
}

#[inline]
fn default_source_kind() -> String {
    "object_store".to_string()
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;

    #[test]
    fn source_defaults_are_safe_for_li_eskg_scope() -> Result<()> {
        let source: Source = serde_json::from_value(serde_json::json!({
            "id": "sensor-source",
            "topic": "sensor.silver",
            "match_pattern": "^sensor/",
            "schema_path": "sensor.avsc"
        }))?;

        assert_eq!(source.source_kind, "object_store");
        Ok(())
    }

    #[test]
    fn source_preserves_semantic_ingestion_filters() -> Result<()> {
        let source: Source = serde_json::from_value(serde_json::json!({
            "id": "mail", "topic": "raw", "match_pattern": ".*",
            "group_id": "email", "content_types": ["text/plain"]
        }))?;
        assert_eq!(source.group_id.as_deref(), Some("email"));
        assert_eq!(source.content_types, vec!["text/plain"]);
        Ok(())
    }
}
