//! Deterministic entry and successor commands for admitted Vision routes.

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};
use thiserror::Error;
use uuid::Uuid;

use crate::admission::{
    AdmittedCommand, AdmittedSource, CommandParts, PipelineCommand,
};
use crate::domain::command::evidence::AdmissionHandle;
use crate::publication::{
    Publication, PublicationError, StepDecision, StepKind, StepRoute,
    valid_event_string,
};

/// Safe routing failures that can be reported without recording event
/// payloads.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum DispatchError {
    /// The canonical record lacks valid identity or the ingress calculation is
    /// malformed.
    #[error("invalid canonical ingress record")]
    InvalidRecord,
    /// The persisted decision did not match the compiled route.
    #[error(transparent)]
    Decision(#[from] PublicationError),
    /// A compiled route referenced an absent step.
    #[error("dispatch route is unavailable")]
    MissingStep,
}

/// Creates first commands for one canonical record, ready for live GOL
/// release.
///
/// Ordinary single-destination routing moves the consumed payload. Forking
/// clones only the copies that will be sent as separate durable commands.
///
/// # Errors
///
/// Rejects a missing or invalid record identity, a tenant or admission
/// mismatch, or an inconsistent publication snapshot.
pub fn entry_commands(
    source: &AdmittedSource<'_>,
    record: Map<String, Value>,
    admission: Option<String>,
    occurred_at: DateTime<Utc>,
) -> Result<Vec<PipelineCommand>, DispatchError> {
    let admission = admission
        .map(AdmissionHandle::try_from)
        .transpose()
        .map_err(|_| DispatchError::InvalidRecord)?;
    entry_commands_with_admission(source, record, admission, occurred_at)
}

pub(crate) fn entry_commands_with_admission(
    source: &AdmittedSource<'_>,
    mut record: Map<String, Value>,
    admission: Option<AdmissionHandle>,
    occurred_at: DateTime<Utc>,
) -> Result<Vec<PipelineCommand>, DispatchError> {
    let publication = source.publication();
    let record_id = record
        .get("record_id")
        .and_then(Value::as_str)
        .filter(|value| valid_event_string(value))
        .ok_or(DispatchError::InvalidRecord)?;
    if record.get("tenant_id").and_then(Value::as_str) !=
        Some(publication.identity().tenant_id()) ||
        record.contains_key("admission")
    {
        return Err(DispatchError::InvalidRecord);
    }

    let lineage = record.get("lineage");
    let correlation_id = observation_correlation_id(
        publication.identity().tenant_id(),
        source.source_id(),
        record_id,
        lineage,
    );
    let attributes = entry_attributes(source, &record, lineage);
    let entity_id = Some(record_id.to_owned());
    normalize_record_source(&mut record, source.source_id());

    let batch = DispatchBatch {
        correlation_id,
        causation_id: correlation_id,
        occurred_at,
        entity_id,
        admission,
        payload: Map::from_iter([(
            "record".to_owned(),
            Value::Object(record),
        )]),
        attributes,
    };
    let execution_id = publication.identity().execution_identity();
    dispatch(publication, source.source().entry_steps(), batch, |step| {
        Uuid::new_v5(
            &correlation_id,
            format!("pipeline:{execution_id}:step:{step}").as_bytes(),
        )
    })
}

/// Creates deterministic children from an already scope-checked, durable
/// result.
///
/// A child must acquire a Gateway handoff proof during release before it is
/// sent to Kafka. This function performs no authorization or broker I/O.
///
/// # Errors
///
/// Rejects missing or inconsistent routing decisions or publication snapshots.
pub fn successor_commands(
    admitted: &AdmittedCommand<'_>,
    result_id: Uuid,
    output: Map<String, Value>,
    occurred_at: DateTime<Utc>,
) -> Result<Vec<PipelineCommand>, DispatchError> {
    let destinations = selected_successors(admitted.step(), &output)?;
    let parent = admitted.command();
    let event_id = parent.event_id();
    let attributes = Map::from_iter([
        (
            "parent_command_id".to_owned(),
            Value::String(event_id.to_string()),
        ),
        (
            "parent_result_id".to_owned(),
            Value::String(result_id.to_string()),
        ),
    ]);
    let batch = DispatchBatch {
        correlation_id: parent.correlation_id(),
        causation_id: result_id,
        occurred_at,
        entity_id: parent.entity_id().map(str::to_owned),
        admission: None,
        payload: output,
        attributes,
    };
    dispatch(admitted.publication(), destinations, batch, |step| {
        Uuid::new_v5(&event_id, format!("step:{step}").as_bytes())
    })
}

/// Computes the same published destinations for dispatch and downstream
/// verification.
pub(crate) fn selected_successors<'a>(
    step: &'a StepRoute,
    output: &Map<String, Value>,
) -> Result<&'a [String], PublicationError> {
    let decision = match step.kind() {
        StepKind::Inference if step.requires_investigation_decision() => {
            StepDecision::Investigate(active_discovery(output)?)
        },
        StepKind::Route => StepDecision::Branch(
            output
                .get("branch")
                .and_then(Value::as_str)
                .ok_or(PublicationError::InvalidDecision)?,
        ),
        StepKind::Filter => StepDecision::Filter(
            output
                .get("filter_accepted")
                .and_then(Value::as_bool)
                .ok_or(PublicationError::InvalidDecision)?,
        ),
        _ => StepDecision::Continue,
    };
    step.successors(decision)
}

/// Check the exact report being handed to the sink before releasing children.
/// Validate the entire list even after an active finding has been observed.
fn active_discovery(
    output: &Map<String, Value>,
) -> Result<bool, PublicationError> {
    let report = output
        .get("data")
        .and_then(|data| data.pointer("/prediction/partition"))
        .filter(|report| report.get("investigate") == Some(&Value::Bool(true)))
        .ok_or(PublicationError::InvalidDecision)?;
    let encoded = output
        .get("record")
        .and_then(|record| record.pointer("/gol_value/partition_report"))
        .and_then(Value::as_str)
        .filter(|wire| wire.len() <= 128 * 1024)
        .ok_or(PublicationError::InvalidDecision)?;
    let stored: Value = serde_json::from_str(encoded)
        .map_err(|_| PublicationError::InvalidDecision)?;
    if &stored != report {
        return Err(PublicationError::InvalidDecision);
    }
    let findings = report
        .pointer("/discovery/findings")
        .and_then(Value::as_array)
        .ok_or(PublicationError::InvalidDecision)?;
    let mut active = false;
    for finding in findings {
        active |= finding
            .get("active")
            .and_then(Value::as_bool)
            .ok_or(PublicationError::InvalidDecision)?;
    }
    Ok(active && report.get("parent_run").is_none())
}

struct DispatchBatch {
    correlation_id: Uuid,
    causation_id: Uuid,
    occurred_at: DateTime<Utc>,
    entity_id: Option<String>,
    admission: Option<AdmissionHandle>,
    payload: Map<String, Value>,
    attributes: Map<String, Value>,
}

fn dispatch(
    publication: &Publication,
    destinations: &[String],
    batch: DispatchBatch,
    event_id_for: impl Fn(&str) -> Uuid,
) -> Result<Vec<PipelineCommand>, DispatchError> {
    let Some((last, forks)) = destinations.split_last() else {
        return Ok(Vec::new());
    };
    let mut commands = Vec::with_capacity(destinations.len());
    for destination in forks {
        let step = publication
            .step(destination)
            .ok_or(DispatchError::MissingStep)?;
        commands.push(PipelineCommand::new(
            publication.identity(),
            step,
            CommandParts {
                event_id: event_id_for(destination),
                correlation_id: batch.correlation_id,
                causation_id: batch.causation_id,
                occurred_at: batch.occurred_at,
                entity_id: batch.entity_id.clone(),
                admission: batch.admission.clone(),
                payload: batch.payload.clone(),
                attributes: batch.attributes.clone(),
            },
        ));
    }

    let step = publication.step(last).ok_or(DispatchError::MissingStep)?;
    commands.push(PipelineCommand::new(
        publication.identity(),
        step,
        CommandParts {
            event_id: event_id_for(last),
            correlation_id: batch.correlation_id,
            causation_id: batch.causation_id,
            occurred_at: batch.occurred_at,
            entity_id: batch.entity_id,
            admission: batch.admission,
            payload: batch.payload,
            attributes: batch.attributes,
        },
    ));
    Ok(commands)
}

fn observation_correlation_id(
    tenant: &str,
    source: &str,
    record: &str,
    lineage: Option<&Value>,
) -> Uuid {
    if let Some(value) = lineage
        .and_then(|lineage| lineage.get("correlation_id"))
        .and_then(Value::as_str) &&
        let Ok(id) = Uuid::parse_str(value)
    {
        return Uuid::new_v5(&id, format!("{source}:{record}").as_bytes());
    }

    Uuid::new_v5(
        &Uuid::NAMESPACE_URL,
        format!("{tenant}:{source}:{record}").as_bytes(),
    )
}

fn entry_attributes(
    source: &AdmittedSource<'_>,
    record: &Map<String, Value>,
    lineage: Option<&Value>,
) -> Map<String, Value> {
    let mut attributes = Map::from_iter([
        (
            "source_id".to_owned(),
            Value::String(source.source_id().to_owned()),
        ),
        (
            "source_topic".to_owned(),
            Value::String(source.source().topic().to_owned()),
        ),
        (
            "input_type".to_owned(),
            record.get("input_type").cloned().unwrap_or(Value::Null),
        ),
        (
            "concurrent_group_id".to_owned(),
            record
                .get("concurrent_group_id")
                .cloned()
                .unwrap_or(Value::Null),
        ),
    ]);

    if let Some(Value::Object(lineage)) = lineage {
        for (attribute, source) in [
            ("ingestion_id", "ingestion_id"),
            ("source_correlation_id", "correlation_id"),
            ("trace_id", "trace_id"),
            ("span_id", "span_id"),
            ("observation_idempotency_key", "idempotency_key"),
        ] {
            attributes.insert(
                attribute.to_owned(),
                lineage.get(source).cloned().unwrap_or(Value::Null),
            );
        }
    }

    attributes
}

fn normalize_record_source(record: &mut Map<String, Value>, source: &str) {
    record
        .entry("source")
        .or_insert_with(|| Value::String(source.to_owned()));
}

#[cfg(test)]
#[path = "../../../tests/unit/ingress/service.rs"]
mod tests;
