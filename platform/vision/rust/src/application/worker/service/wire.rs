//! Pipeline event projection and scientific result validation.

use std::time::Duration;

use chrono::{DateTime, Utc};
use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use serde::Deserialize;
use serde::de::IgnoredAny;
use serde_json::{Map, Value, json};
use uuid::Uuid;

use super::{
    Delivery, WorkerDestination, WorkerPublication, WorkerServiceError,
};
use crate::admission::{AdmittedCommand, PipelineCommand};
use crate::execution_output::{CommitReceipt, ExecutionOutput};
use crate::execution_policy::EventKey;
use crate::ingress::{selected_successors, successor_commands};
use crate::ledger::{ExecutionDiagnostic, ExecutionLease};
use crate::publication::StepRoute;

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum WorkerReply {
    Completed { output: Map<String, Value> },
    Failed { failure: WorkerFailure },
}

pub(super) enum ScientificOutcome {
    Completed { output: ExecutionOutput },
    Failed { failure: WorkerFailure },
    CommittedCausalFailure,
}

pub(super) fn decode_worker_outcome(
    reply: Value,
) -> Result<ScientificOutcome, serde_json::Error> {
    match serde_json::from_value(reply)? {
        WorkerReply::Completed { output } => {
            Ok(ScientificOutcome::Completed {
                output: ExecutionOutput::Dynamic(output),
            })
        },
        WorkerReply::Failed { failure } => {
            Ok(ScientificOutcome::Failed { failure })
        },
    }
}

impl ScientificOutcome {
    pub(super) fn diagnostic(code: ErrorCode, phase: VisionPhase) -> Self {
        Self::Failed {
            failure: WorkerFailure {
                code,
                diagnostic: ExecutionDiagnostic::new(code, phase),
            },
        }
    }
}

#[derive(Deserialize)]
#[serde(try_from = "DiagnosticEnvelope")]
pub(super) struct WorkerFailure {
    code: ErrorCode,
    diagnostic: ExecutionDiagnostic,
}

impl WorkerFailure {
    pub(super) const fn diagnostic(&self) -> ExecutionDiagnostic {
        self.diagnostic
    }

    pub(super) const fn code(&self) -> ErrorCode {
        self.code
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DiagnosticEnvelope {
    code: String,
    phase: String,
    occurrence_id: Uuid,
}

impl TryFrom<DiagnosticEnvelope> for WorkerFailure {
    type Error = WorkerServiceError;

    fn try_from(value: DiagnosticEnvelope) -> Result<Self, Self::Error> {
        let codes = [
            ErrorCode::AccessDenied,
            ErrorCode::IfcViolation,
            ErrorCode::ConcurrentConflict,
            ErrorCode::Unavailable,
            ErrorCode::DeadlineExceeded,
            ErrorCode::Expired,
            ErrorCode::InvalidInput,
            ErrorCode::InvalidResult,
            ErrorCode::Internal,
        ];
        let phases = [
            VisionPhase::Execute,
            VisionPhase::Dispatch,
            VisionPhase::Result,
            VisionPhase::Ledger,
            VisionPhase::RunningLineage,
            VisionPhase::RuntimeOpen,
            VisionPhase::Handler,
        ];
        let code = codes
            .into_iter()
            .find(|code| code.as_str() == value.code)
            .ok_or(WorkerServiceError::InvalidResult)?;
        let phase = phases
            .into_iter()
            .find(|phase| phase.as_str() == value.phase)
            .ok_or(WorkerServiceError::InvalidResult)?;
        if value.occurrence_id.is_nil() {
            return Err(WorkerServiceError::InvalidResult);
        }

        Ok(Self {
            code,
            diagnostic: ExecutionDiagnostic::with_occurrence_id(
                code,
                phase,
                value.occurrence_id,
            ),
        })
    }
}

pub(super) fn decode_diagnostic(
    value: Value,
) -> Result<WorkerFailure, WorkerServiceError> {
    serde_json::from_value(value)
        .map_err(|_| WorkerServiceError::InvalidResult)
}

pub(super) fn command_payload(
    delivery: &Delivery<'_>,
) -> Result<Map<String, Value>, WorkerServiceError> {
    let Value::Object(mut object) = serialize_command(delivery.command())?
    else {
        return Err(WorkerServiceError::InvalidResult);
    };
    object.insert(
        "admission".to_owned(),
        Value::String(delivery.gol.admission().to_owned()),
    );
    object.remove("lineage");
    Ok(object)
}

pub(super) fn fenced_command_payload(
    delivery: &Delivery<'_>,
    lease: &ExecutionLease,
) -> Result<Map<String, Value>, WorkerServiceError> {
    Ok(Map::from_iter([
        (
            "command".to_owned(),
            Value::Object(command_payload(delivery)?),
        ),
        (
            "execution_fence".to_owned(),
            json!({"lease_token": lease.dispatch_token()}),
        ),
    ]))
}

pub(super) fn identity_outcome(
    command: &PipelineCommand,
    mut output: Map<String, Value>,
) -> Result<ScientificOutcome, WorkerServiceError> {
    let record = command
        .payload()
        .get("record")
        .and_then(Value::as_object)
        .ok_or(WorkerServiceError::InvalidResult)?;
    let Some(Value::Array(observations)) = output.remove("data") else {
        return Err(WorkerServiceError::InvalidResult);
    };
    let observations = observations
        .into_iter()
        .map(|value| match value {
            Value::Object(observation) => Ok(observation),
            _ => Err(WorkerServiceError::InvalidResult),
        })
        .collect::<Result<Vec<_>, _>>()?;

    // Earlier journal rows duplicated the Python-decoded record. The
    // execution fence already binds the exact input payload. Replay that
    // record so Python's number encoding cannot change its admitted form.
    if output
        .remove("record")
        .is_some_and(|prior| !prior.is_object()) ||
        !output.is_empty()
    {
        return Err(WorkerServiceError::InvalidResult);
    }

    Ok(ScientificOutcome::Completed {
        output: ExecutionOutput::Resolution {
            record: record.clone(),
            observations,
        },
    })
}

pub(super) fn committed_sink_outcome(
    command: &PipelineCommand,
) -> Result<ScientificOutcome, WorkerServiceError> {
    let record = command
        .payload()
        .get("record")
        .and_then(Value::as_object)
        .ok_or(WorkerServiceError::InvalidResult)?;
    Ok(ScientificOutcome::Completed {
        output: ExecutionOutput::Persistence(CommitReceipt {
            record: record.clone(),
        }),
    })
}

pub(super) fn sink_outcome(
    command: &PipelineCommand,
    outcome: Result<ScientificOutcome, WorkerServiceError>,
    committed: bool,
) -> Result<ScientificOutcome, WorkerServiceError> {
    if committed {
        return committed_sink_outcome(command);
    }

    let output = match outcome? {
        ScientificOutcome::Completed { output } => output.into_payload(),
        failure @ ScientificOutcome::Failed { .. } => return Ok(failure),
        ScientificOutcome::CommittedCausalFailure => {
            return Err(WorkerServiceError::InvalidResult);
        },
    };
    let no_effect = command
        .payload()
        .get("data")
        .and_then(Value::as_array)
        .is_some_and(Vec::is_empty);
    if !no_effect {
        return Err(WorkerServiceError::SinkCommitUnconfirmed);
    }
    if !valid_sink_result(command, &output) {
        return Err(WorkerServiceError::InvalidResult);
    }

    committed_sink_outcome(command)
}

fn valid_sink_result(
    command: &PipelineCommand,
    output: &Map<String, Value>,
) -> bool {
    output.len() == 2 &&
        output.get("record").is_some_and(|record| {
            record.is_object() &&
                Some(record) == command.payload().get("record")
        }) &&
        output
            .get("data")
            .and_then(Value::as_object)
            .is_some_and(|data| {
                data.len() == 1 &&
                    data.get("persisted").and_then(Value::as_bool) ==
                        Some(true)
            })
}

pub(super) fn command_publication(
    command: &PipelineCommand,
) -> Result<WorkerPublication, WorkerServiceError> {
    if command.admission().is_some() || command.lineage().is_none() {
        return Err(WorkerServiceError::InvalidResult);
    }

    Ok(WorkerPublication {
        destination: WorkerDestination::Commands(command.resource_class()),
        key: command.event_id().into(),
        correlation_id: command.correlation_id().into(),
        payload: serialize_command(command)?,
    })
}

fn serialize_command(
    command: &PipelineCommand,
) -> Result<Value, WorkerServiceError> {
    serde_json::to_value(command)
        .map_err(|_| WorkerServiceError::InvalidResult)
}

pub(super) struct ResultEvent {
    event_id: Uuid,
    attempt: u32,
    occurred_at: DateTime<Utc>,
    body: Value,
}

impl ResultEvent {
    pub(super) fn completed(
        command: &PipelineCommand,
        duration: Duration,
        output: Map<String, Value>,
    ) -> Result<Self, WorkerServiceError> {
        validate_record_scope(command, &output)?;
        let attempt = command.attempt();
        let event_id = result_id(command.event_id(), "completed", attempt);
        let occurred_at = Utc::now();
        let mut body = event_envelope(
            command,
            event_id,
            occurred_at,
            "completed",
            attempt,
        );

        body.insert(
            "duration_seconds".to_owned(),
            json!(duration.as_secs_f64()),
        );
        body.insert("output".to_owned(), Value::Object(output));
        Ok(Self {
            event_id,
            attempt,
            occurred_at,
            body: Value::Object(body),
        })
    }

    pub(super) fn replay(
        admitted: &AdmittedCommand<'_>,
        body: Value,
    ) -> Result<Self, WorkerServiceError> {
        let command = admitted.command();
        let event = CompletedEnvelope::deserialize(&body)
            .map_err(|_| WorkerServiceError::InvalidResult)?;
        event.verify_producer(command, admitted.step(), command.event_id())?;
        if event.attempt < command.attempt() {
            return Err(WorkerServiceError::InvalidResult);
        }
        let output = body
            .get("output")
            .and_then(Value::as_object)
            .ok_or(WorkerServiceError::InvalidResult)?;
        validate_record_scope(command, output)?;

        Ok(Self {
            event_id: event.event_id,
            attempt: event.attempt,
            occurred_at: event.occurred_at,
            body,
        })
    }

    pub(super) fn failed(
        command: &PipelineCommand,
        attempt: u32,
        diagnostic: Value,
    ) -> Self {
        let event_id = result_id(command.event_id(), "failed", attempt);
        let occurred_at = Utc::now();
        let mut body =
            event_envelope(command, event_id, occurred_at, "failed", attempt);

        body.insert("duration_seconds".to_owned(), json!(0.0));
        body.insert("output".to_owned(), Value::Object(Map::new()));
        body.insert("failure".to_owned(), diagnostic);
        Self {
            event_id,
            attempt,
            occurred_at,
            body: Value::Object(body),
        }
    }

    pub(super) const fn event_id(&self) -> Uuid {
        self.event_id
    }

    pub(super) const fn attempt(&self) -> u32 {
        self.attempt
    }

    pub(super) const fn body(&self) -> &Value {
        &self.body
    }

    pub(super) fn successors(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<Vec<PipelineCommand>, WorkerServiceError> {
        let output = self
            .body
            .get("output")
            .and_then(Value::as_object)
            .ok_or(WorkerServiceError::InvalidResult)?;
        Ok(successor_commands(
            admitted,
            self.event_id,
            output.clone(),
            self.occurred_at,
        )?)
    }

    pub(super) fn into_publication(
        self,
        command: &PipelineCommand,
        destination: WorkerDestination,
    ) -> WorkerPublication {
        let mut payload = self.body;
        if let Some(fields) = payload.as_object_mut() {
            fields.remove("admission");
        }

        WorkerPublication {
            destination,
            key: self.event_id.into(),
            correlation_id: command.correlation_id().into(),
            payload,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CompletedEnvelope<'a> {
    schema_version: u32,
    event_id: Uuid,
    correlation_id: Uuid,
    causation_id: Uuid,
    occurred_at: DateTime<Utc>,
    tenant_id: &'a str,
    entity_id: Option<&'a str>,
    pipeline: &'a str,
    command_id: Uuid,
    step: &'a str,
    step_type: crate::publication::StepKind,
    resource_class: crate::publication::ResourceClass,
    status: &'a str,
    attempt: u32,
    duration_seconds: f64,
    #[serde(rename = "output")]
    _output: IgnoredAny,
}

impl CompletedEnvelope<'_> {
    /// A replay and a successor must agree on the producer of a durable
    /// result.
    fn verify_producer(
        &self,
        command: &PipelineCommand,
        step: &StepRoute,
        command_id: Uuid,
    ) -> Result<(), WorkerServiceError> {
        if self.schema_version != 1 ||
            self.status != "completed" ||
            self.event_id !=
                result_id(command_id, "completed", self.attempt) ||
            self.correlation_id != command.correlation_id() ||
            self.causation_id != command_id ||
            self.tenant_id != command.identity().tenant_id() ||
            self.pipeline != command.identity().execution_identity() ||
            self.entity_id != command.entity_id() ||
            self.command_id != command_id ||
            self.step != step.id() ||
            self.step_type != step.kind() ||
            self.resource_class != step.kind().resource_class() ||
            self.attempt > step.max_retries() ||
            !self.duration_seconds.is_finite() ||
            self.duration_seconds < 0.0
        {
            return Err(WorkerServiceError::InvalidResult);
        }
        Ok(())
    }
}

/// A signed command identifier fixes the parent command and the destination.
/// Verify this binding before trusting a broker-supplied lookup coordinate.
pub(super) fn parent_command_id(
    command: &PipelineCommand,
) -> Result<Uuid, WorkerServiceError> {
    let parent = command
        .attributes()
        .get("parent_command_id")
        .and_then(Value::as_str)
        .and_then(|id| Uuid::parse_str(id).ok())
        .ok_or(WorkerServiceError::InvalidResult)?;
    let expected = Uuid::new_v5(
        &parent,
        format!("step:{}", command.step_id()).as_bytes(),
    );
    if expected != command.event_id() {
        return Err(WorkerServiceError::InvalidResult);
    }
    Ok(parent)
}

/// Compare the complete command input with the checkpointed parent output.
/// A retry can change delivery time and attempt, while keeping the same data.
pub(super) fn verify_parent_output(
    command: &PipelineCommand,
    parent: &StepRoute,
    body: &Value,
) -> Result<(), WorkerServiceError> {
    let event = CompletedEnvelope::deserialize(body)
        .map_err(|_| WorkerServiceError::InvalidResult)?;
    event.verify_producer(command, parent, parent_command_id(command)?)?;
    if command.causation_id() != Some(event.event_id) ||
        command.attributes().get("parent_result_id") !=
            Some(&json!(event.event_id)) ||
        body.get("output").and_then(Value::as_object) !=
            Some(command.payload()) ||
        !selected_successors(parent, command.payload())
            .map_err(|_| WorkerServiceError::InvalidResult)?
            .iter()
            .any(|id| id == command.step_id())
    {
        return Err(WorkerServiceError::InvalidResult);
    }
    Ok(())
}

fn validate_record_scope(
    command: &PipelineCommand,
    output: &Map<String, Value>,
) -> Result<(), WorkerServiceError> {
    let record = output
        .get("record")
        .and_then(Value::as_object)
        .ok_or(WorkerServiceError::InvalidResult)?;
    let source = record
        .get("storage_path")
        .and_then(Value::as_str)
        .ok_or(WorkerServiceError::InvalidResult)?;
    let tenant = record.get("tenant_id");
    let source_tenant = command
        .payload()
        .get("record")
        .and_then(|record| record.get("tenant_id"));
    if Some(source) != command.storage_path() ||
        tenant != source_tenant ||
        tenant.is_some_and(|tenant| {
            tenant.as_str() != Some(command.identity().tenant_id())
        })
    {
        return Err(WorkerServiceError::InvalidResult);
    }

    Ok(())
}

impl WorkerPublication {
    /// Match the exact running or completed envelope for one recovery.
    ///
    /// The caller supplies the key of a result it has already checked against
    /// the durable checkpoint. Without that key only running is admissible.
    /// The observation time must have the wire format but is local to this
    /// delivery. This comparison conveys no publication authority.
    #[must_use]
    pub fn matches_recovery_lineage(
        &self,
        command: &PipelineCommand,
        observed: Option<EventKey>,
    ) -> bool {
        let Some(at) = self
            .payload
            .get("occurred_at")
            .and_then(Value::as_str)
            .and_then(|raw| raw.parse::<DateTime<Utc>>().ok())
        else {
            return false;
        };
        // Restate the recovery contract independently. A change to the
        // producer must not silently change the accepted references.
        let status = if observed.is_some() {
            "completed"
        } else {
            "running"
        };
        let attempt = command.attempt();
        let event_id = Uuid::new_v5(
            &command.event_id(),
            format!("lineage:{status}:{attempt}").as_bytes(),
        );
        let trace = command
            .attributes()
            .get("trace_id")
            .and_then(Value::as_str)
            .filter(|s| {
                s.len() == 32 &&
                    s.bytes().all(|b| {
                        b.is_ascii_hexdigit() && !b.is_ascii_uppercase()
                    })
            });
        self.destination == WorkerDestination::Lineage &&
            self.key.as_uuid() == event_id &&
            self.correlation_id.as_uuid() == command.correlation_id() &&
            self.payload ==
                json!({
                    "schema_version": 1,
                    "event_id": event_id,
                    "correlation_id": command.correlation_id(),
                    "causation_id": command.event_id(),
                    "occurred_at": at,
                    "tenant_id": command.identity().tenant_id(),
                    "entity_id": command.entity_id(),
                    "pipeline": command.identity().execution_identity(),
                    "command_id": command.event_id(),
                    "step": command.step_id(),
                    "step_type": command.step_kind(),
                    "resource_class": command.resource_class(),
                    "status": status,
                    "attempt": attempt,
                    "input_refs": command.causation_id().as_slice(),
                    "output_refs": observed.map(EventKey::as_uuid).as_slice(),
                    "attributes": command.attributes(),
                    "trace_id": trace,
                })
    }
}

pub(super) fn lineage_event(
    command: &PipelineCommand,
    status: &str,
    attempt: u32,
    result_id: Option<Uuid>,
) -> WorkerPublication {
    let event_id = Uuid::new_v5(
        &command.event_id(),
        format!("lineage:{status}:{attempt}").as_bytes(),
    );
    let mut body =
        event_envelope(command, event_id, Utc::now(), status, attempt);
    let input_refs = command
        .causation_id()
        .map(|id| id.to_string())
        .into_iter()
        .collect::<Vec<_>>();
    let output_refs = result_id
        .map(|id| id.to_string())
        .into_iter()
        .collect::<Vec<_>>();

    body.insert("input_refs".to_owned(), json!(input_refs));
    body.insert("output_refs".to_owned(), json!(output_refs));
    body.insert("attributes".to_owned(), json!(command.attributes()));
    body.insert(
        "trace_id".to_owned(),
        json!(
            command
                .attributes()
                .get("trace_id")
                .and_then(Value::as_str)
                .filter(|value| value.len() == 32 &&
                    value.bytes().all(
                        |byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f')
                    ))
        ),
    );

    WorkerPublication {
        destination: WorkerDestination::Lineage,
        key: event_id.into(),
        correlation_id: command.correlation_id().into(),
        payload: Value::Object(body),
    }
}

fn result_id(command_id: Uuid, status: &str, attempt: u32) -> Uuid {
    Uuid::new_v5(&command_id, format!("result:{status}:{attempt}").as_bytes())
}

fn event_envelope(
    command: &PipelineCommand,
    event_id: Uuid,
    occurred_at: DateTime<Utc>,
    status: &str,
    attempt: u32,
) -> Map<String, Value> {
    Map::from_iter([
        ("schema_version".to_owned(), json!(1)),
        ("event_id".to_owned(), json!(event_id)),
        ("correlation_id".to_owned(), json!(command.correlation_id())),
        ("causation_id".to_owned(), json!(command.event_id())),
        ("occurred_at".to_owned(), json!(occurred_at)),
        (
            "tenant_id".to_owned(),
            json!(command.identity().tenant_id()),
        ),
        ("entity_id".to_owned(), json!(command.entity_id())),
        (
            "pipeline".to_owned(),
            json!(command.identity().execution_identity()),
        ),
        ("command_id".to_owned(), json!(command.event_id())),
        ("step".to_owned(), json!(command.step_id())),
        ("step_type".to_owned(), json!(command.step_kind())),
        ("resource_class".to_owned(), json!(command.resource_class())),
        ("status".to_owned(), json!(status)),
        ("attempt".to_owned(), json!(attempt)),
    ])
}
