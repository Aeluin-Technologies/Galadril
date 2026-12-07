//! Transport validation for immutable Vision source events and commands.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use thiserror::Error;
use uuid::Uuid;

use crate::publication::{
    Publication, PublicationCatalog, PublicationId, ResourceClass,
    SourceRoute, StepKind, StepRoute, valid_event_string,
};

/// Header identifying the tenant of a record published by Intake.
pub const TENANT_HEADER: &str = "galadril-tenant-id";
/// Header identifying the logical pipeline selected by Intake.
pub const PIPELINE_HEADER: &str = "galadril-pipeline-id";
/// Header pinning the immutable Registry revision selected by Intake.
pub const REVISION_HEADER: &str = "galadril-pipeline-revision";

pub(crate) const MAX_PIPELINE_MESSAGE_BYTES: usize = 1_048_576;

/// Safe categories for transport rejections.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum AdmissionError {
    /// Kafka omitted, duplicated, or provided a malformed identity header.
    #[error("invalid Kafka publication headers")]
    InvalidHeaders,
    /// The published immutable identity is absent from the trusted snapshot.
    #[error("runtime publication is unavailable")]
    UnknownPublication,
    /// The payload tenant, source, or topic does not match the publication.
    #[error("source record does not match the published route")]
    SourceRouteMismatch,
    /// The command body violates the durable wire contract.
    #[error("invalid pipeline command")]
    InvalidCommand,
    /// The step, resource class, attempt, or payload tenant violates its
    /// route.
    #[error("command does not match the published step")]
    CommandRouteMismatch,
}

/// Decodes publication coordinates from Intake's original Kafka headers.
///
/// The caller must receive these headers from the broker on an Intake-owned
/// producer boundary. Coordinate matching precedes GOL permission checks.
///
/// # Errors
///
/// Rejects missing, duplicate, non-UTF-8, or invalid identity values. Header
/// key comparison is ASCII case-insensitive.
pub fn parse_publication_headers<'a>(
    headers: impl IntoIterator<Item = (&'a str, Option<&'a [u8]>)>,
) -> Result<PublicationId, AdmissionError> {
    let (mut tenant, mut pipeline, mut revision) = (None, None, None);
    for (key, value) in headers {
        let field = if key.eq_ignore_ascii_case(TENANT_HEADER) {
            &mut tenant
        } else if key.eq_ignore_ascii_case(PIPELINE_HEADER) {
            &mut pipeline
        } else if key.eq_ignore_ascii_case(REVISION_HEADER) {
            &mut revision
        } else {
            continue;
        };
        if field.is_some() {
            return Err(AdmissionError::InvalidHeaders);
        }
        let bytes = value.ok_or(AdmissionError::InvalidHeaders)?;
        *field = Some(
            std::str::from_utf8(bytes)
                .map_err(|_| AdmissionError::InvalidHeaders)?,
        );
    }

    let (Some(tenant), Some(pipeline), Some(revision)) =
        (tenant, pipeline, revision)
    else {
        return Err(AdmissionError::InvalidHeaders);
    };
    PublicationId::new(tenant, pipeline, revision)
        .map_err(|_| AdmissionError::InvalidHeaders)
}

/// A source record bound to a published ingest edge before live authorization.
pub struct AdmittedSource<'a> {
    publication: &'a Publication,
    source: &'a SourceRoute,
    source_id: &'a str,
}

impl<'a> AdmittedSource<'a> {
    /// Returns the exact immutable publication supplying this source binding.
    pub fn publication(&self) -> &'a Publication {
        self.publication
    }

    /// Returns the source ID that matched the publication.
    pub fn source_id(&self) -> &'a str {
        self.source_id
    }

    /// Returns the declared source and its first execution edges.
    pub fn source(&self) -> &'a SourceRoute {
        self.source
    }
}

/// Matches a decoded record to the exact tenant, publication, source and
/// topic.
///
/// # Errors
///
/// Rejects unknown publications, tenant conflicts, and undeclared source or
/// topic combinations.
pub fn admit_source<'a>(
    catalogue: &'a PublicationCatalog,
    identity: &PublicationId,
    record_tenant: &str,
    source_id: &'a str,
    topic: &str,
) -> Result<AdmittedSource<'a>, AdmissionError> {
    if record_tenant != identity.tenant_id() {
        return Err(AdmissionError::SourceRouteMismatch);
    }
    let publication = catalogue
        .get(identity)
        .ok_or(AdmissionError::UnknownPublication)?;
    let source = publication
        .source(source_id)
        .filter(|source| source.topic() == topic)
        .ok_or(AdmissionError::SourceRouteMismatch)?;

    Ok(AdmittedSource {
        publication,
        source,
        source_id,
    })
}

/// A validated durable command preserving the Pipeline v1 wire schema.
#[derive(Serialize)]
#[serde(transparent)]
pub struct PipelineCommand {
    wire: WireCommand,
    #[serde(skip)]
    identity: PublicationId,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct WireCommand {
    schema_version: u32,
    event_id: Uuid,
    correlation_id: Uuid,
    causation_id: Option<Uuid>,
    occurred_at: DateTime<Utc>,
    tenant_id: String,
    entity_id: Option<String>,
    pipeline: String,
    step: String,
    step_type: StepKind,
    resource_class: ResourceClass,
    admission: Option<String>,
    lineage: Option<String>,
    #[serde(default)]
    attempt: u32,
    #[serde(default)]
    payload: Map<String, Value>,
    #[serde(default)]
    attributes: Map<String, Value>,
}

impl PipelineCommand {
    /// Decodes a command body without changing its durable identity or
    /// timestamp.
    ///
    /// # Errors
    ///
    /// Rejects bodies larger than 1 MiB before parsing. Rejects invalid JSON,
    /// an unsupported schema version, missing durable IDs, invalid tenant or
    /// execution identity, invalid opaque tokens, or an attempt that cannot
    /// be represented in the execution ledger.
    pub fn decode(bytes: &[u8]) -> Result<Self, AdmissionError> {
        if bytes.len() > MAX_PIPELINE_MESSAGE_BYTES {
            return Err(AdmissionError::InvalidCommand);
        }

        let wire: WireCommand = serde_json::from_slice(bytes)
            .map_err(|_| AdmissionError::InvalidCommand)?;
        let identity = PublicationId::parse(&wire.pipeline)
            .map_err(|_| AdmissionError::InvalidCommand)?;
        if wire.schema_version != 1 ||
            identity.tenant_id() != wire.tenant_id ||
            !valid_event_string(&wire.step) ||
            wire.entity_id
                .as_deref()
                .is_some_and(|value| !valid_event_string(value)) ||
            wire.admission
                .as_deref()
                .is_some_and(|value| !valid_admission_handle(value)) ||
            wire.lineage
                .as_deref()
                .is_some_and(|value| !valid_lineage_proof(value)) ||
            i32::try_from(wire.attempt).is_err()
        {
            return Err(AdmissionError::InvalidCommand);
        }

        Ok(Self { wire, identity })
    }

    pub(crate) fn new(
        identity: &PublicationId,
        step: &StepRoute,
        parts: CommandParts,
    ) -> Self {
        Self {
            wire: WireCommand {
                schema_version: 1,
                event_id: parts.event_id,
                correlation_id: parts.correlation_id,
                causation_id: Some(parts.causation_id),
                occurred_at: parts.occurred_at,
                tenant_id: identity.tenant_id().to_owned(),
                entity_id: parts.entity_id,
                pipeline: identity.execution_identity(),
                step: step.id().to_owned(),
                step_type: step.kind(),
                resource_class: step.kind().resource_class(),
                admission: parts.admission,
                lineage: None,
                attempt: 0,
                payload: parts.payload,
                attributes: parts.attributes,
            },
            identity: identity.clone(),
        }
    }

    /// Returns the immutable publication selected by the command.
    pub fn identity(&self) -> &PublicationId {
        &self.identity
    }

    /// Returns the canonical publication identity carried in the wire command.
    pub fn execution_identity(&self) -> &str {
        &self.wire.pipeline
    }

    /// Returns the durable command ID used for replay and idempotency.
    pub fn event_id(&self) -> Uuid {
        self.wire.event_id
    }

    /// Returns the observation or timer correlation ID.
    pub fn correlation_id(&self) -> Uuid {
        self.wire.correlation_id
    }

    /// Returns the upstream command, result, or ingress observation identity.
    pub fn causation_id(&self) -> Option<Uuid> {
        self.wire.causation_id
    }

    /// Returns the timestamp originally carried by this delivery.
    pub fn occurred_at(&self) -> DateTime<Utc> {
        self.wire.occurred_at
    }

    /// Returns the optional lineage and persistence entity identity.
    pub fn entity_id(&self) -> Option<&str> {
        self.wire.entity_id.as_deref()
    }

    /// Returns the published execution step addressed by this command.
    pub fn step_id(&self) -> &str {
        &self.wire.step
    }

    /// Returns the declared step kind.
    pub fn step_kind(&self) -> StepKind {
        self.wire.step_type
    }

    /// Returns the durable command topic's resource lane.
    pub fn resource_class(&self) -> ResourceClass {
        self.wire.resource_class
    }

    /// Returns the command's attempt, beginning at zero.
    pub fn attempt(&self) -> u32 {
        self.wire.attempt
    }

    /// Returns the record payload and its accumulated step output.
    pub fn payload(&self) -> &Map<String, Value> {
        &self.wire.payload
    }

    /// Returns stable ingress or upstream result metadata.
    pub fn attributes(&self) -> &Map<String, Value> {
        &self.wire.attributes
    }

    /// Returns the storage URI presented for live GOL scope validation.
    pub fn storage_path(&self) -> Option<&str> {
        self.wire
            .payload
            .get("record")?
            .get("storage_path")?
            .as_str()
    }

    /// Returns an opaque live admission handle, when available.
    pub fn admission(&self) -> Option<&str> {
        self.wire.admission.as_deref()
    }

    /// Returns the durable handoff proof verified by Gateway on each delivery.
    pub fn lineage(&self) -> Option<&str> {
        self.wire.lineage.as_deref()
    }

    /// Installs the fresh Gateway admission returned by proof resumption.
    ///
    /// # Errors
    ///
    /// Rejects empty, overlong, or malformed admission handles.
    pub fn install_admission(
        &mut self,
        admission: String,
    ) -> Result<(), AdmissionError> {
        if !valid_admission_handle(&admission) {
            return Err(AdmissionError::InvalidCommand);
        }

        self.wire.admission = Some(admission);
        Ok(())
    }

    /// Installs the durable handoff proof and discards the live admission.
    ///
    /// # Errors
    ///
    /// Rejects empty or overlong proofs.
    pub fn release(&mut self, lineage: String) -> Result<(), AdmissionError> {
        if !valid_lineage_proof(&lineage) {
            return Err(AdmissionError::InvalidCommand);
        }

        self.wire.admission = None;
        self.wire.lineage = Some(lineage);
        Ok(())
    }
}

pub(crate) struct CommandParts {
    pub event_id: Uuid,
    pub correlation_id: Uuid,
    pub causation_id: Uuid,
    pub occurred_at: DateTime<Utc>,
    pub entity_id: Option<String>,
    pub admission: Option<String>,
    pub payload: Map<String, Value>,
    pub attributes: Map<String, Value>,
}

pub(crate) fn valid_admission_handle(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 4096 &&
        !value.chars().any(|character| {
            character.is_whitespace() || character.is_control()
        })
}

fn valid_lineage_proof(value: &str) -> bool {
    !value.is_empty() && value.len() <= 65_536
}

/// A command matched to a trusted route before live GOL authorization.
pub struct AdmittedCommand<'a> {
    publication: &'a Publication,
    step: &'a StepRoute,
    command: &'a PipelineCommand,
    scheduled: bool,
}

impl<'a> AdmittedCommand<'a> {
    /// Returns the exact publication under which the command can execute.
    pub fn publication(&self) -> &'a Publication {
        self.publication
    }

    /// Returns the step compiled from the trusted publication.
    pub fn step(&self) -> &'a StepRoute {
        self.step
    }

    /// Returns the decoded incoming command.
    pub fn command(&self) -> &'a PipelineCommand {
        self.command
    }

    /// Reports whether the published schedule and exact occurrence matched.
    pub fn is_scheduled(&self) -> bool {
        self.scheduled
    }

    /// Creates the next attempt under the same logical command identity.
    ///
    /// The caller must enforce the retry eligibility of the failure and obtain
    /// a fresh Gateway publication decision before enqueueing the retry.
    /// A valid handoff proof replaces any live handle during durable dispatch.
    pub fn retry(
        &self,
        occurred_at: DateTime<Utc>,
    ) -> Option<PipelineCommand> {
        self.retry_after(self.command.attempt(), occurred_at)
    }

    /// Creates a retry after the latest failure returned by the execution
    /// ledger.
    ///
    /// The caller must bind the ledger record to this command and check that
    /// its failure is retryable before publishing the next attempt.
    pub fn retry_after(
        &self,
        failed_attempt: u32,
        occurred_at: DateTime<Utc>,
    ) -> Option<PipelineCommand> {
        let attempt = failed_attempt.checked_add(1)?;
        if failed_attempt < self.command.attempt() ||
            attempt > self.step.max_retries() ||
            i32::try_from(attempt).is_err()
        {
            return None;
        }

        let mut wire = self.command.wire.clone();
        wire.attempt = attempt;
        if !self.is_scheduled() {
            wire.occurred_at = occurred_at;
        }
        if wire.lineage.is_some() {
            wire.admission = None;
        }

        Some(PipelineCommand {
            wire,
            identity: self.command.identity.clone(),
        })
    }
}

/// Checks that the command matches its tenant, revision, step and broker lane.
///
/// # Errors
///
/// Rejects unknown publications, unknown steps, a wrong kind or resource lane,
/// attempts above the published retry budget, malformed timer occurrences, or
/// a conflicting record tenant.
pub fn admit_command<'a>(
    catalogue: &'a PublicationCatalog,
    command: &'a PipelineCommand,
    lane: ResourceClass,
) -> Result<AdmittedCommand<'a>, AdmissionError> {
    let publication = catalogue
        .get(command.identity())
        .ok_or(AdmissionError::UnknownPublication)?;
    let step = publication
        .step(command.step_id())
        .ok_or(AdmissionError::CommandRouteMismatch)?;
    let record_tenant = command
        .payload()
        .get("record")
        .and_then(|record| record.get("tenant_id"));
    if step.kind() != command.step_kind() ||
        step.kind().resource_class() != lane ||
        command.resource_class() != lane ||
        command.attempt() > step.max_retries() ||
        record_tenant.is_some_and(|tenant| {
            tenant.as_str() != Some(command.identity().tenant_id())
        })
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }

    let scheduled = crate::schedule::verify_scheduled_command(command, step)?;
    Ok(AdmittedCommand {
        publication,
        step,
        command,
        scheduled,
    })
}

#[cfg(test)]
#[path = "../../../../tests/unit/command/admission.rs"]
mod tests;
