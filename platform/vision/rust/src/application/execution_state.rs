//! Durable command ownership and replay contracts for admitted Vision work.

use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use thiserror::Error;
use uuid::Uuid;

use crate::ResultCheckpoint;
use crate::domain::command::evidence::valid_checkpoint;
pub(crate) use crate::execution_fingerprint::admission_fingerprint;
use crate::execution_fingerprint::payload_fingerprint;
pub use crate::execution_policy::{FailureDisposition, LeaseDuration};
pub use crate::execution_repository::ExecutionRepository as ExecutionLedger;
use crate::gol::VerifiedInputDigest;
use crate::publication::{PublicationId, valid_event_string};
pub use crate::result_codec::ResultWire;
pub(crate) use crate::result_codec::has_transient_authority;

/// Ledger failures suitable for structured operational reporting.
#[derive(Debug, Error)]
pub enum LedgerError {
    /// The command cannot be represented in the existing execution schema.
    #[error("invalid execution command")]
    InvalidCommand,
    /// The delivery skipped an attempt or requested a retry after closure.
    #[error("execution attempt is out of sequence")]
    InvalidAttempt,
    /// The claim belongs to a different delivery or an unpinned legacy row.
    #[error("execution claim conflicts with command scope")]
    ScopeConflict,
    /// The claim expired, was reassigned, or already reached a terminal state.
    #[error("execution lease no longer grants write authority")]
    LeaseLost,
    /// The sink already committed its graph and outbox changes.
    #[error("sink effects require completion recovery")]
    SinkEffectCommitted,
    /// A replayed or new result could not be bound to the execution scope.
    #[error("execution result does not match the admitted command")]
    InvalidResult,
    /// Persisted execution state violates the ledger contract.
    #[error("invalid persisted execution state")]
    InvalidState,
    /// The store operation failed without publishing private database details.
    #[error("execution ledger storage operation failed")]
    Storage,
}

/// Stable ledger identity for a command after live GOL admission.
#[derive(Clone, Debug)]
pub struct ExecutionCommand {
    publication: PublicationId,
    command_id: crate::execution_policy::ExecutionCommandId,
    correlation_id: Uuid,
    step: crate::domain::schedule::StepId,
    attempt: i32,
    execution_identity: String,
    idempotency_key: String,
    sink_scope: Option<Box<SinkScope>>,
}

#[derive(Clone, Debug)]
struct SinkScope {
    admission: Option<[u8; 32]>,
    payload: [u8; 32],
}

impl ExecutionCommand {
    /// Binds a Kafka delivery to the trusted immutable publication and step.
    ///
    /// # Errors
    ///
    /// Rejects a noncanonical step name or attempt outside the SQL integer
    /// range. The caller must complete GOL admission before using the
    /// resulting command to acquire ownership or recover an outcome.
    pub fn new(
        publication: PublicationId,
        command_id: Uuid,
        correlation_id: Uuid,
        step: &str,
        attempt: u32,
    ) -> Result<Self, LedgerError> {
        if !valid_event_string(step) || step.contains('\0') {
            return Err(LedgerError::InvalidCommand);
        }
        let attempt =
            i32::try_from(attempt).map_err(|_| LedgerError::InvalidCommand)?;
        let execution_identity = publication.execution_identity();
        let idempotency_key =
            format!("vision/1/{execution_identity}/{command_id}/{step}");

        Ok(Self {
            publication,
            command_id: command_id.into(),
            correlation_id,
            step: crate::domain::schedule::StepId::try_from(step.to_owned())
                .map_err(|_| LedgerError::InvalidCommand)?,
            attempt,
            execution_identity,
            idempotency_key,
            sink_scope: None,
        })
    }

    /// Binds sink effect recovery to the admitted handle and complete payload.
    ///
    /// # Errors
    ///
    /// Fails if the handle is invalid or the payload cannot be fingerprinted.
    pub fn with_sink_scope(
        mut self,
        admission: &str,
        payload: &Map<String, Value>,
    ) -> Result<Self, LedgerError> {
        self.sink_scope = Some(Box::new(SinkScope {
            admission: Some(admission_fingerprint(admission)?),
            payload: payload_fingerprint(payload)?,
        }));

        Ok(self)
    }

    /// Binds a read-only sink lookup to the original payload without a handle.
    ///
    /// # Errors
    ///
    /// Fails if the payload cannot be fingerprinted.
    pub fn with_sink_lookup_payload(
        mut self,
        payload: &Map<String, Value>,
    ) -> Result<Self, LedgerError> {
        self.sink_scope = Some(Box::new(SinkScope {
            admission: None,
            payload: payload_fingerprint(payload)?,
        }));
        Ok(self)
    }

    pub(crate) fn can_claim(&self) -> bool {
        self.sink_scope
            .as_ref()
            .is_none_or(|scope| scope.admission.is_some())
    }

    pub(crate) fn sink_admission_fingerprint(&self) -> Option<&[u8]> {
        self.sink_scope.as_ref().and_then(|scope| {
            scope.admission.as_ref().map(<[u8; 32]>::as_slice)
        })
    }

    pub(crate) fn sink_payload_fingerprint(&self) -> Option<&[u8]> {
        self.sink_scope
            .as_ref()
            .map(|scope| scope.payload.as_slice())
    }

    /// Returns the trusted immutable publication.
    pub const fn publication(&self) -> &PublicationId {
        &self.publication
    }

    /// Returns the command event ID, stable across retries.
    pub const fn command_id(&self) -> Uuid {
        self.command_id.as_uuid()
    }

    /// Returns the causal correlation ID expected in the result.
    pub const fn correlation_id(&self) -> Uuid {
        self.correlation_id
    }

    /// Returns the step in the selected revision.
    pub fn step(&self) -> &str {
        self.step.as_str()
    }

    /// Returns the delivery attempt, using the persisted SQL representation.
    pub const fn attempt(&self) -> i32 {
        self.attempt
    }

    /// Returns the canonical pipeline identity carried by Vision events.
    pub fn execution_identity(&self) -> &str {
        &self.execution_identity
    }

    /// Returns the tenant- and revision-qualified logical execution key.
    pub fn idempotency_key(&self) -> &str {
        &self.idempotency_key
    }

    pub(crate) fn legacy_key(&self) -> String {
        format!(
            "{}:{}:{}",
            self.command_id(),
            self.execution_identity,
            self.step()
        )
    }

    pub(crate) fn verify_result(
        &self,
        result: &Value,
        attempt: i32,
    ) -> Result<(), LedgerError> {
        let uuid_at = |field: &str| {
            result
                .get(field)
                .and_then(Value::as_str)
                .and_then(|value| Uuid::parse_str(value).ok())
        };
        if uuid_at("command_id") != Some(self.command_id()) ||
            uuid_at("correlation_id") != Some(self.correlation_id) ||
            result.get("tenant_id").and_then(Value::as_str) !=
                Some(self.publication.tenant_id()) ||
            result.get("pipeline").and_then(Value::as_str) !=
                Some(self.execution_identity()) ||
            result.get("step").and_then(Value::as_str) != Some(self.step()) ||
            result.get("attempt").and_then(Value::as_i64) !=
                Some(i64::from(attempt)) ||
            result.get("status").and_then(Value::as_str) !=
                Some("completed") ||
            result.get("output").and_then(Value::as_object).is_none() ||
            result
                .get("failure")
                .is_some_and(|failure| !failure.is_null())
        {
            return Err(LedgerError::InvalidResult);
        }

        Ok(())
    }
}

/// Unique write capability issued by one committed claim acquisition.
///
/// The application retains the live resource reservation until the worker
/// exits or confirms drain independently of the lease's write authority.
pub struct ExecutionLease {
    pub(crate) command: ExecutionCommand,
    pub(crate) token: crate::execution_policy::LeaseToken,
    pub(crate) sink_effect_committed: bool,
}

impl ExecutionLease {
    /// Returns the identity and attempt this lease can write.
    pub const fn command(&self) -> &ExecutionCommand {
        &self.command
    }

    /// Returns the claim capability for a trusted sink's private request.
    pub(crate) const fn dispatch_token(&self) -> Uuid {
        self.token.as_uuid()
    }

    /// Returns whether the acquisition recovered a committed sink transaction.
    pub const fn sink_effect_was_committed(&self) -> bool {
        self.sink_effect_committed
    }
}

/// Published effect-free native computation eligible for prepared recovery.
#[derive(Clone, Copy, Eq, PartialEq)]
pub enum NativePreparationCapability {
    /// Forward the admitted input.
    Forward,
    /// Evaluate a published filter.
    Filter,
    /// Match a published metadata route.
    Metadata,
}

impl NativePreparationCapability {
    pub(crate) const fn as_str(self) -> &'static str {
        match self {
            Self::Forward => "forward",
            Self::Filter => "filter",
            Self::Metadata => "metadata",
        }
    }
}

/// Authenticated input evidence for one exact effect-free native delivery.
///
/// The authorizing Gateway response must verify the digest on the signed
/// handoff before the controller may construct this evidence.
pub struct VerifiedNativeInput {
    recovery: VerifiedNativeRecovery,
    admission_digest: [u8; 32],
}

impl VerifiedNativeInput {
    #[cfg(test)]
    pub(crate) fn from_gateway(
        command: &ExecutionCommand,
        admission: &str,
        capability: NativePreparationCapability,
        digest: [u8; 32],
    ) -> Result<Self, LedgerError> {
        VerifiedNativeRecovery::from_digest(command, capability, digest)
            .bind_admission(admission)
    }

    pub(crate) fn check(
        &self,
        command: &ExecutionCommand,
    ) -> Result<(), LedgerError> {
        self.recovery.check(command)
    }

    pub(crate) const fn input_digest(&self) -> &[u8] {
        self.recovery.input_digest()
    }

    pub(crate) const fn admission_digest(&self) -> &[u8] {
        self.admission_digest.as_slice()
    }

    pub(crate) const fn capability(&self) -> &'static str {
        self.recovery.capability()
    }
}

/// Authenticated native input whose scope does not convey execution authority.
#[derive(Clone, Copy)]
pub struct VerifiedNativeRecovery {
    command_scope: [u8; 32],
    input_digest: [u8; 32],
    capability: NativePreparationCapability,
}

impl VerifiedNativeRecovery {
    pub(crate) fn from_gateway(
        command: &ExecutionCommand,
        capability: NativePreparationCapability,
        verified: VerifiedInputDigest,
    ) -> Result<Self, LedgerError> {
        let digest = verified
            .for_command(
                command.publication(),
                command.step(),
                command.command_id(),
            )
            .ok_or(LedgerError::ScopeConflict)?;
        Ok(Self::from_digest(command, capability, digest))
    }

    fn from_digest(
        command: &ExecutionCommand,
        capability: NativePreparationCapability,
        digest: [u8; 32],
    ) -> Self {
        Self {
            command_scope: native_scope(command),
            input_digest: digest,
            capability,
        }
    }

    pub(crate) fn bind_admission(
        self,
        admission: &str,
    ) -> Result<VerifiedNativeInput, LedgerError> {
        Ok(VerifiedNativeInput {
            recovery: self,
            admission_digest: admission_fingerprint(admission)?,
        })
    }

    pub(crate) fn check(
        &self,
        command: &ExecutionCommand,
    ) -> Result<(), LedgerError> {
        if command.sink_scope.is_some() ||
            self.command_scope != native_scope(command)
        {
            return Err(LedgerError::ScopeConflict);
        }
        Ok(())
    }

    pub(crate) const fn input_digest(&self) -> &[u8] {
        self.input_digest.as_slice()
    }

    pub(crate) const fn capability(&self) -> &'static str {
        self.capability.as_str()
    }
}

/// Opaque signed authorization returned after a confirmed native Running send.
pub struct NativeAuthorization(String);

impl NativeAuthorization {
    pub(crate) fn parse(value: String) -> Result<Self, LedgerError> {
        if !valid_checkpoint(&value) || value.chars().any(char::is_control) {
            return Err(LedgerError::InvalidState);
        }
        Ok(Self(value))
    }

    /// Borrows the private signed receipt.
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

/// State of a native candidate under the current fenced claim.
pub enum NativeRecoveryCandidate {
    /// The command has no staged result.
    Missing,
    /// The result predates signed authorization and needs the original
    /// admission.
    Legacy {
        /// Whether the original worker staged a verified input fingerprint.
        input_bound: bool,
    },
    /// Exact result bytes and a confirmed Gateway authorization receipt.
    Authorized(PreparedNativeRecovery),
}

/// The immutable result and authorization staged together before broker
/// release.
pub struct PreparedNativeRecovery {
    pub(crate) wire: ResultWire,
    pub(crate) authorization: NativeAuthorization,
}

impl PreparedNativeRecovery {
    /// Returns the exact staged result.
    pub const fn wire(&self) -> &ResultWire {
        &self.wire
    }

    /// Returns the signed baseline for Gateway's private recovery endpoint.
    pub const fn authorization(&self) -> &NativeAuthorization {
        &self.authorization
    }
}

fn native_scope(command: &ExecutionCommand) -> [u8; 32] {
    let mut digest = Sha256::new();
    digest.update(command.idempotency_key().as_bytes());
    digest.update(command.correlation_id().as_bytes());
    digest.update(command.attempt().to_be_bytes());
    digest.finalize().into()
}

/// Exact staged result and its relationship to the current Gateway admission.
pub struct PreparedNativeResult {
    wire: ResultWire,
    same_admission: bool,
}

impl PreparedNativeResult {
    pub(crate) const fn new(wire: ResultWire, same_admission: bool) -> Self {
        Self {
            wire,
            same_admission,
        }
    }

    /// Borrows the exact staged bytes.
    pub const fn wire(&self) -> &ResultWire {
        &self.wire
    }

    /// Reports whether the active admission prepared the staged result.
    pub const fn same_admission(&self) -> bool {
        self.same_admission
    }

    /// Takes ownership of the exact staged bytes.
    pub fn into_wire(self) -> ResultWire {
        self.wire
    }
}

/// Completed result and its opaque Gateway signature, when installed.
pub struct CompletedResult {
    wire: ResultWire,
    checkpoint: Option<ResultCheckpoint>,
}

impl CompletedResult {
    /// Pairs exact result bytes with an optional legacy checkpoint.
    ///
    /// # Errors
    ///
    /// Fails for malformed or oversized checkpoint text.
    pub fn new(
        wire: ResultWire,
        checkpoint: Option<String>,
    ) -> Result<Self, LedgerError> {
        let checkpoint = checkpoint
            .map(ResultCheckpoint::parse)
            .transpose()
            .map_err(|_| LedgerError::InvalidState)?;
        Ok(Self { wire, checkpoint })
    }

    /// Returns the result with the exact bytes covered by the checkpoint.
    pub const fn wire(&self) -> &ResultWire {
        &self.wire
    }

    /// Returns the private signed checkpoint if this row was written with one.
    pub fn checkpoint(&self) -> Option<&str> {
        self.checkpoint.as_ref().map(ResultCheckpoint::as_str)
    }
}

/// Durable outcome of a claim made after live GOL admission.
pub enum Claim {
    /// The caller can dispatch one execution under this lease.
    Acquired(ExecutionLease),
    /// Replay the cached result after checking its full GOL scope.
    Completed(CompletedResult),
    /// Replay the persisted next attempt or terminal failure publication.
    Failed(PersistedFailure),
    /// An execution owner still has a live write lease.
    InProgress,
}

/// Privacy-safe diagnostic for a failed or deferred execution.
#[derive(Clone, Copy, Debug)]
pub struct ExecutionDiagnostic {
    code: ErrorCode,
    phase: VisionPhase,
    occurrence_id: Uuid,
}

impl ExecutionDiagnostic {
    /// Creates a diagnostic with a stable occurrence ID for recovery.
    pub fn new(code: ErrorCode, phase: VisionPhase) -> Self {
        Self::with_occurrence_id(code, phase, Uuid::new_v4())
    }

    /// Preserves the occurrence ID of an existing typed failure.
    pub const fn with_occurrence_id(
        code: ErrorCode,
        phase: VisionPhase,
        occurrence_id: Uuid,
    ) -> Self {
        Self {
            code,
            phase,
            occurrence_id,
        }
    }

    pub(crate) const fn code(self) -> ErrorCode {
        self.code
    }

    pub(crate) const fn phase(self) -> VisionPhase {
        self.phase
    }

    pub(crate) const fn occurrence_id(self) -> Uuid {
        self.occurrence_id
    }

    /// Returns the existing structured failure payload without private
    /// diagnostics.
    pub fn wire_value(self) -> Value {
        json!({
            "code": self.code.as_str(),
            "phase": self.phase.as_str(),
            "occurrence_id": self.occurrence_id.to_string(),
        })
    }
}

/// Durable failure data for retry or terminal publication without redispatch.
#[derive(Debug)]
pub struct PersistedFailure {
    pub(crate) attempt: i32,
    pub(crate) next_attempt: Option<i32>,
    pub(crate) diagnostic: Value,
}

impl PersistedFailure {
    /// Returns the last attempt that dispatched and recorded a failure.
    pub const fn attempt(&self) -> i32 {
        self.attempt
    }

    /// Returns the next attempt to publish, when permitted by the recorded
    /// policy.
    pub const fn next_attempt(&self) -> Option<i32> {
        self.next_attempt
    }

    /// Returns the structured diagnostic in its existing pipeline wire format.
    pub const fn diagnostic(&self) -> &Value {
        &self.diagnostic
    }
}

#[cfg(test)]
#[path = "../../tests/unit/persistence/ledger.rs"]
mod tests;
