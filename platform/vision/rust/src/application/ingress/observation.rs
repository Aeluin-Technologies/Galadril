//! Intake evidence adapter for the canonical Vision record consumed by
//! workers.

use chrono::{DateTime, NaiveDateTime, SecondsFormat, Utc};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use thiserror::Error;

use crate::domain::command::evidence::AdmissionHandle;
use crate::gol::source_object_id;
use crate::publication::{valid_event_string, valid_segment};

/// Safe categories for rejecting invalid Intake evidence.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum NormalizationError {
    /// An authorization assertion is missing or conflicts with the broker
    /// scope.
    #[error("invalid Intake authorization context")]
    Authorization,
    /// The decoded payload violates the canonical observation contract.
    #[error("invalid Intake observation")]
    Observation,
}

/// An immutable canonical record and the separate server admission handle.
pub struct NormalizedIntake {
    source: String,
    record: Map<String, Value>,
    admission: Option<AdmissionHandle>,
}

impl NormalizedIntake {
    /// Returns Intake's declared source for lookup within the identified
    /// publication.
    pub fn source_hint(&self) -> &str {
        &self.source
    }

    /// Transfers the canonical record and admission to deterministic entry
    /// dispatch.
    pub fn into_parts(self) -> (Map<String, Value>, Option<String>) {
        (
            self.record,
            self.admission.map(|handle| handle.as_str().to_owned()),
        )
    }

    pub(crate) fn into_admitted_parts(
        self,
    ) -> (Map<String, Value>, Option<AdmissionHandle>) {
        (self.record, self.admission)
    }
}

/// Normalizes a decoded Galadril Avro payload after its Kafka identity is
/// parsed.
///
/// All tenant contexts must agree with the broker tenant. A live admission
/// handle must target the exact raw object identified by the storage URI. The
/// handle stays separate from the canonical record and its raw payload. The
/// caller must obtain live Gateway authorization before publishing anything.
///
/// # Errors
///
/// Rejects malformed observations, absent or conflicting Intake authorization,
/// or invalid admission handles and source object bindings.
pub fn normalize_intake(
    tenant: &str,
    schema_source: &str,
    mut raw: Map<String, Value>,
    fallback_time: DateTime<Utc>,
) -> Result<NormalizedIntake, NormalizationError> {
    let candidate = match raw.get("observation") {
        Some(observation) if !observation.is_null() => {
            modern_observation(observation)?
        },
        _ => legacy_observation(&raw, schema_source, fallback_time)?,
    };
    let admission =
        intake_admission(&raw, tenant, candidate.storage_path.as_deref())?;
    if let Some(authz) = raw.get_mut("authz").and_then(Value::as_object_mut) {
        authz.remove("gol_admission");
    }

    let record = candidate.into_record(raw, tenant, schema_source);
    let source = record
        .get("source")
        .and_then(Value::as_str)
        .ok_or(NormalizationError::Observation)?
        .to_owned();
    Ok(NormalizedIntake {
        source,
        record,
        admission,
    })
}

#[derive(Deserialize)]
struct IntakeAuthorization<'a> {
    tenant: Option<&'a str>,
    tenant_id: Option<&'a str>,
    source_principal: &'a str,
    execution_identity: &'a str,
    authentication_provenance: &'a str,
    delegation_id: &'a str,
    requested_permission: &'a str,
    requested_resource: &'a str,
    gol_admission: Option<&'a str>,
    #[serde(borrow)]
    tuples: Vec<IntakeTuple<'a>>,
}

#[derive(Deserialize)]
struct IntakeTuple<'a> {
    resource: &'a str,
    #[serde(rename = "relation")]
    _relation: IntakeRelation,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum IntakeRelation {
    Parent,
    Owner,
    Reader,
    Processor,
}

fn intake_admission(
    payload: &Map<String, Value>,
    tenant: &str,
    storage: Option<&str>,
) -> Result<Option<AdmissionHandle>, NormalizationError> {
    let authz = payload
        .get("authz")
        .ok_or(NormalizationError::Authorization)?;
    let authz = IntakeAuthorization::deserialize(authz)
        .map_err(|_| NormalizationError::Authorization)?;
    let payload_tenant = match payload.get("tenant_id") {
        Some(value) => {
            Some(value.as_str().ok_or(NormalizationError::Authorization)?)
        },
        None => None,
    };
    let scope = format!("raw:{tenant}/");
    let tenants = [payload_tenant, authz.tenant, authz.tenant_id];
    if !valid_segment(tenant, 1, 64) ||
        tenants.iter().all(Option::is_none) ||
        tenants
            .into_iter()
            .flatten()
            .any(|value| normalize_tenant(value) != tenant) ||
        authz.source_principal != "service:intake" ||
        authz.execution_identity != "service:intake" ||
        authz.authentication_provenance.trim().is_empty() ||
        authz.delegation_id.trim().is_empty() ||
        authz.requested_permission != "materialize" ||
        !authz.requested_resource.starts_with(&scope) ||
        authz.tuples.is_empty() ||
        authz
            .tuples
            .iter()
            .any(|tuple| !tuple.resource.starts_with(&scope))
    {
        return Err(NormalizationError::Authorization);
    }

    let Some(handle) = authz.gol_admission else {
        return Ok(None);
    };
    let storage = storage.ok_or(NormalizationError::Authorization)?;
    let resource = source_object_id(storage, tenant)
        .map_err(|_| NormalizationError::Authorization)?;
    if resource != authz.requested_resource {
        return Err(NormalizationError::Authorization);
    }

    AdmissionHandle::try_from(handle.to_owned())
        .map(Some)
        .map_err(|_| NormalizationError::Authorization)
}

fn normalize_tenant(value: &str) -> &str {
    let value = value.trim();
    value.strip_prefix("tenant:").map_or(value, str::trim)
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
enum InputType {
    Image,
    Audio,
    Video,
    Document,
    Text,
    Transaction,
    Tabular,
    Structured,
    PointCloud,
    Depth,
    Thermal,
    Radar,
    Lidar,
    Sensor,
    Binary,
}

impl InputType {
    fn as_str(self) -> &'static str {
        match self {
            Self::Image => "image",
            Self::Audio => "audio",
            Self::Video => "video",
            Self::Document => "document",
            Self::Text => "text",
            Self::Transaction => "transaction",
            Self::Tabular => "tabular",
            Self::Structured => "structured",
            Self::PointCloud => "point_cloud",
            Self::Depth => "depth",
            Self::Thermal => "thermal",
            Self::Radar => "radar",
            Self::Lidar => "lidar",
            Self::Sensor => "sensor",
            Self::Binary => "binary",
        }
    }

    fn legacy(source: &str) -> &'static str {
        let value = source.trim().to_ascii_uppercase();
        let kind = value.strip_suffix("_SOURCE").unwrap_or(&value);
        Self::deserialize(Value::String(kind.to_owned()))
            .map_or("data", Self::as_str)
    }
}

#[derive(Deserialize)]
struct ObservationPayload<'a> {
    uri: &'a str,
    media_type: &'a str,
    content_hash: &'a str,
    hash_algorithm: &'a str,
    #[serde(rename = "size_bytes")]
    _size_bytes: u64,
    #[serde(rename = "byte_offset")]
    _byte_offset: Option<u64>,
    #[serde(rename = "byte_length")]
    _byte_length: Option<u64>,
}

#[derive(Deserialize)]
struct ObservationSource<'a> {
    source_id: &'a str,
    source_kind: &'a str,
    bucket: &'a str,
    object_key: &'a str,
}

#[derive(Deserialize)]
struct ObservationLineage<'a> {
    ingestion_id: &'a str,
    source_event_id: &'a str,
    correlation_id: &'a str,
    schema_version: &'a str,
    idempotency_key: &'a str,
    trace_id: Option<&'a str>,
    span_id: Option<&'a str>,
}

impl ObservationLineage<'_> {
    fn is_valid(&self) -> bool {
        [
            self.ingestion_id,
            self.source_event_id,
            self.correlation_id,
            self.schema_version,
            self.idempotency_key,
        ]
        .into_iter()
        .all(|value| !value.is_empty()) &&
            self.trace_id
                .is_none_or(|value| valid_trace_component(value, 32)) &&
            self.span_id
                .is_none_or(|value| valid_trace_component(value, 16))
    }
}

fn valid_trace_component(value: &str, width: usize) -> bool {
    value.len() == width &&
        value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

#[derive(Deserialize)]
struct Observation<'a> {
    observation_id: &'a str,
    input_type: InputType,
    #[serde(borrow)]
    source: ObservationSource<'a>,
    #[serde(borrow)]
    payload: ObservationPayload<'a>,
    #[serde(borrow)]
    lineage: ObservationLineage<'a>,
    concurrent_group_id: Option<&'a str>,
}

struct CanonicalFields {
    record_id: String,
    source_id: String,
    source_kind: Option<String>,
    storage_path: Option<String>,
    input_type: &'static str,
    timestamp: DateTime<Utc>,
    timestamp_end: Option<DateTime<Utc>>,
    ingested_at: DateTime<Utc>,
    source_metadata: Value,
    payload_ref: Value,
    quality: Value,
    spatial: Value,
    lineage: Value,
    concurrent_group_id: Option<String>,
}

impl CanonicalFields {
    fn into_record(
        self,
        raw: Map<String, Value>,
        tenant: &str,
        schema_source: &str,
    ) -> Map<String, Value> {
        let metadata = json!({
            "input_type": self.input_type,
            "mime_type": raw.get("mime_type"),
            "language": raw.get("language"),
            "source_kind": self.source_kind,
        });
        let event_type = match self.input_type {
            "audio" => "Communication",
            "text" | "document" => "DocumentPublished",
            "transaction" => "Transaction",
            _ if !schema_source.is_empty() &&
                schema_source != "UNKNOWN" &&
                !schema_source.ends_with("_source") =>
            {
                schema_source
            },
            _ => "Observation",
        };

        Map::from_iter([
            ("record_id".to_owned(), Value::String(self.record_id)),
            ("tenant_id".to_owned(), Value::String(tenant.to_owned())),
            ("source".to_owned(), Value::String(self.source_id)),
            (
                "storage_path".to_owned(),
                self.storage_path.map_or(Value::Null, Value::String),
            ),
            (
                "event_type".to_owned(),
                Value::String(event_type.to_owned()),
            ),
            (
                "input_type".to_owned(),
                Value::String(self.input_type.to_owned()),
            ),
            ("modality".to_owned(), Value::String("data".to_owned())),
            ("timestamp".to_owned(), timestamp_value(self.timestamp)),
            (
                "timestamp_end".to_owned(),
                self.timestamp_end.map_or(Value::Null, timestamp_value),
            ),
            ("ingested_at".to_owned(), timestamp_value(self.ingested_at)),
            ("source_metadata".to_owned(), self.source_metadata),
            ("payload_ref".to_owned(), self.payload_ref),
            ("quality".to_owned(), self.quality),
            ("spatial".to_owned(), self.spatial),
            ("lineage".to_owned(), self.lineage),
            (
                "concurrent_group_id".to_owned(),
                self.concurrent_group_id.map_or(Value::Null, Value::String),
            ),
            ("raw_payload".to_owned(), Value::Object(raw)),
            ("metadata".to_owned(), metadata),
        ])
    }
}

fn modern_observation(
    value: &Value,
) -> Result<CanonicalFields, NormalizationError> {
    let observation = Observation::deserialize(value)
        .map_err(|_| NormalizationError::Observation)?;
    if !valid_event_string(observation.observation_id) ||
        !observation.lineage.is_valid() ||
        [
            observation.source.source_id,
            observation.source.source_kind,
            observation.source.bucket,
            observation.source.object_key,
            observation.payload.uri,
            observation.payload.media_type,
            observation.payload.content_hash,
            observation.payload.hash_algorithm,
        ]
        .into_iter()
        .any(str::is_empty)
    {
        return Err(NormalizationError::Observation);
    }

    let timestamp = optional_timestamp(value.get("event_time"))?
        .ok_or(NormalizationError::Observation)?;
    let timestamp_end = optional_timestamp(value.get("event_time_end"))?;
    let ingested_at = optional_timestamp(value.get("ingestion_time"))?
        .ok_or(NormalizationError::Observation)?;
    let quality = value
        .get("quality")
        .filter(|quality| quality.is_object())
        .cloned()
        .unwrap_or_else(|| Value::Object(Map::new()));

    Ok(CanonicalFields {
        record_id: observation.observation_id.to_owned(),
        source_id: observation.source.source_id.to_owned(),
        source_kind: Some(observation.source.source_kind.to_owned()),
        storage_path: Some(observation.payload.uri.to_owned()),
        input_type: observation.input_type.as_str(),
        timestamp,
        timestamp_end,
        ingested_at,
        source_metadata: value
            .get("source")
            .cloned()
            .ok_or(NormalizationError::Observation)?,
        payload_ref: value
            .get("payload")
            .cloned()
            .ok_or(NormalizationError::Observation)?,
        quality,
        spatial: value
            .get("spatial")
            .and_then(modern_spatial)
            .unwrap_or(Value::Null),
        lineage: value
            .get("lineage")
            .cloned()
            .ok_or(NormalizationError::Observation)?,
        concurrent_group_id: observation
            .concurrent_group_id
            .map(str::to_owned),
    })
}

fn legacy_observation(
    raw: &Map<String, Value>,
    schema_source: &str,
    fallback: DateTime<Utc>,
) -> Result<CanonicalFields, NormalizationError> {
    let record_id = raw
        .get("id")
        .and_then(Value::as_str)
        .filter(|id| valid_event_string(id))
        .ok_or(NormalizationError::Observation)?;
    let source = raw
        .get("source")
        .and_then(Value::as_str)
        .unwrap_or("unknown");
    let timestamp =
        optional_timestamp(raw.get("timestamp"))?.unwrap_or(fallback);
    let ingested_at =
        optional_timestamp(raw.get("ingested_at"))?.unwrap_or(fallback);

    Ok(CanonicalFields {
        record_id: record_id.to_owned(),
        source_id: source.to_owned(),
        source_kind: None,
        storage_path: raw
            .get("storage_path")
            .and_then(Value::as_str)
            .map(str::to_owned),
        input_type: InputType::legacy(schema_source),
        timestamp,
        timestamp_end: None,
        ingested_at,
        source_metadata: Value::Null,
        payload_ref: Value::Null,
        quality: Value::Object(Map::new()),
        spatial: raw
            .get("geometry")
            .and_then(legacy_spatial)
            .unwrap_or(Value::Null),
        lineage: Value::Null,
        concurrent_group_id: None,
    })
}

fn optional_timestamp(
    value: Option<&Value>,
) -> Result<Option<DateTime<Utc>>, NormalizationError> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Number(value)) => value
            .as_i64()
            .and_then(DateTime::from_timestamp_millis)
            .map(Some)
            .ok_or(NormalizationError::Observation),
        Some(Value::String(value)) => DateTime::parse_from_rfc3339(value)
            .map(|date| Some(date.to_utc()))
            .or_else(|_| {
                value
                    .parse::<NaiveDateTime>()
                    .map(|date| Some(date.and_utc()))
            })
            .map_err(|_| NormalizationError::Observation),
        _ => Err(NormalizationError::Observation),
    }
}

fn timestamp_value(timestamp: DateTime<Utc>) -> Value {
    Value::String(timestamp.to_rfc3339_opts(SecondsFormat::Millis, true))
}

fn modern_spatial(spatial: &Value) -> Option<Value> {
    let latitude = spatial.get("latitude")?.as_f64()?;
    let longitude = spatial.get("longitude")?.as_f64()?;
    valid_point(latitude, longitude).then(|| json!({
        "reference_system": spatial.get("reference_system").and_then(Value::as_str).unwrap_or("WGS84"),
        "latitude": latitude,
        "longitude": longitude,
        "altitude_meters": spatial.get("altitude_meters"),
        "accuracy_meters": spatial.get("accuracy_meters").and_then(Value::as_f64).unwrap_or(0.0),
        "geometry_wkt": spatial.get("geometry_wkt"),
        "covariance": spatial.get("covariance").cloned().unwrap_or_else(|| json!([])),
    }))
}

fn legacy_spatial(geometry: &Value) -> Option<Value> {
    let top = geometry.get("top_left_lat")?.as_f64()?;
    let left = geometry.get("top_left_lon")?.as_f64()?;
    let bottom = geometry.get("bottom_right_lat")?.as_f64()?;
    let right = geometry.get("bottom_right_lon")?.as_f64()?;
    let latitude = f64::midpoint(top, bottom);
    let longitude = f64::midpoint(left, right);
    let latitude_delta = (top - latitude).to_radians();
    let longitude_delta = (left - longitude).to_radians();
    let haversine = (latitude_delta / 2.0).sin().powi(2) +
        latitude.to_radians().cos() *
            top.to_radians().cos() *
            (longitude_delta / 2.0).sin().powi(2);
    let accuracy = 2.0 * 6_371_008.8 * haversine.clamp(0.0, 1.0).sqrt().asin();

    valid_point(latitude, longitude).then(|| {
        json!({
            "latitude": latitude,
            "longitude": longitude,
            "accuracy_meters": accuracy,
        })
    })
}

fn valid_point(latitude: f64, longitude: f64) -> bool {
    (-90.0..=90.0).contains(&latitude) && (-180.0..=180.0).contains(&longitude)
}

#[cfg(test)]
#[path = "../../../tests/unit/ingress/observation.rs"]
mod tests;
