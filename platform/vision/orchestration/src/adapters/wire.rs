//! Versioned control messages exchanged with trusted execution adapters.

use std::num::NonZeroU64;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use thiserror::Error;

use crate::model::ModelError;
pub use crate::model::{
    RayActorIdentity, Requirements, ResourceVector, RuntimeName, WorkerId,
};

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(try_from = "u8", into = "u8")]
struct ProtocolVersion;

impl TryFrom<u8> for ProtocolVersion {
    type Error = WireError;

    fn try_from(value: u8) -> Result<Self, Self::Error> {
        if value == u8::from(Self) {
            return Ok(Self);
        }

        Err(WireError::UnsupportedVersion)
    }
}

impl From<ProtocolVersion> for u8 {
    fn from(_: ProtocolVersion) -> Self {
        1
    }
}

/// The metadata and arguments of a single worker control operation.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Operation {
    /// Provisions exactly the requested worker generation and runtime profile.
    Start {
        /// Generation allocated by the controller.
        worker: WorkerId,
        /// Name of the configured scientific environment.
        profile: RuntimeName,
        /// Capacity reserved for the generation.
        resources: Requirements,
    },
    /// Creates a recoverable named actor for a previously journaled claim.
    StartRecoverable {
        /// Generation allocated by the controller.
        worker: WorkerId,
        /// Unique creation fence recorded before launching the actor.
        nonce: WorkerId,
        /// Name of the configured scientific environment.
        profile: RuntimeName,
        /// Capacity reserved for the generation.
        resources: Requirements,
    },
    /// Identifies a prepared actor without accepting any scientific work.
    Inspect {
        /// Generation whose creation was journaled.
        worker: WorkerId,
        /// The exact creation fence persisted by the controller.
        nonce: WorkerId,
    },
    /// Retires a concrete previously identified actor.
    Reconcile {
        /// Generation whose resources remain reserved.
        worker: WorkerId,
        /// The exact creation fence persisted by the controller.
        nonce: WorkerId,
        /// Actor, job and cluster identity persisted for this claim.
        identity: RayActorIdentity,
    },
    /// Loads a model from the runtime's approved profile.
    Load {
        /// Generation that owns the loaded model.
        worker: WorkerId,
        /// Name of the immutable model.
        model: RuntimeName,
    },
    /// Executes one previously admitted command.
    Execute {
        /// Generation eligible to execute the command.
        worker: WorkerId,
        /// Trusted capability selected by the controller.
        entrypoint: RuntimeName,
        /// Capability-specific command. Large values travel by reference.
        input: Map<String, Value>,
    },
    /// Submits one execution without waiting for its scientific result.
    BeginExecution {
        /// Generation that exclusively owns the in-flight call.
        worker: WorkerId,
        /// Trusted capability selected by the controller.
        entrypoint: RuntimeName,
        /// Capability-specific command.
        input: Map<String, Value>,
    },
    /// Collects the sole execution assigned to a generation, without waiting.
    PollExecution {
        /// Generation with one admitted execution.
        worker: WorkerId,
    },
    /// Drains the generation and confirms it has stopped.
    Destroy {
        /// Generation to retire.
        worker: WorkerId,
    },
    /// Queries the known state of a generation.
    Status {
        /// Generation to reconcile.
        worker: WorkerId,
    },
}

/// A correlated operation scoped to a single execution adapter session.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    version: ProtocolVersion,
    id: NonZeroU64,
    operation: Operation,
}

impl Request {
    /// Creates a request using the current protocol version.
    #[must_use]
    pub const fn new(id: NonZeroU64, operation: Operation) -> Self {
        Self {
            version: ProtocolVersion,
            id,
            operation,
        }
    }

    /// Decodes one request frame.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid message or unsupported version.
    pub fn decode(frame: &[u8]) -> Result<Self, WireError> {
        Ok(serde_json::from_slice(frame)?)
    }

    /// Encodes the request without a transport delimiter.
    ///
    /// # Errors
    ///
    /// Returns an error if serialization fails.
    pub fn encode(&self) -> Result<Vec<u8>, WireError> {
        Ok(serde_json::to_vec(self)?)
    }

    /// Returns the admitted worker operation.
    #[must_use]
    pub const fn operation(&self) -> &Operation {
        &self.operation
    }
}

/// What the adapter can prove about a worker generation.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum WorkerStatus {
    /// The tracked generation has stopped.
    Absent,
    /// The generation is reachable. Its jobs may still be running.
    Ready,
    /// The adapter cannot establish liveness or cessation.
    Unknown,
}

/// Bounded failure classes reported without backend or command details.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum AdapterError {
    /// The operation cannot be decoded or validated.
    InvalidRequest,
    /// The runtime profile is unavailable in the trusted catalogue.
    UnknownProfile,
    /// The adapter could not identify the generation.
    UnknownWorker,
    /// The generation has already been provisioned.
    WorkerExists,
    /// An admitted operation is already in progress.
    WorkerBusy,
    /// The transition is forbidden in the generation's current state.
    InvalidState,
    /// The worker reported a scientific execution or startup failure.
    WorkerFailure,
    /// The adapter could not prove that the generation stopped.
    TerminationUnconfirmed,
    /// The runtime or adapter is unavailable.
    Unavailable,
}

/// The typed outcome of a single worker operation.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Outcome {
    /// The requested lifecycle transition completed.
    Ack,
    /// The completed command's capability-specific result.
    Result {
        /// Handler result object.
        output: Map<String, Value>,
    },
    /// Reconciliation evidence scoped to the requested worker.
    Status {
        /// State observed by the adapter.
        state: WorkerStatus,
    },
    /// The requested execution remains in flight.
    Pending,
    /// Identity evidence for a journaled actor.
    Identity {
        /// Concrete Ray identity tied to the requested worker and nonce.
        identity: RayActorIdentity,
    },
    /// The requested operation failed.
    Error {
        /// Stable category of adapter failure.
        code: AdapterError,
    },
}

/// A response that must match the request before the controller applies it.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Response {
    version: ProtocolVersion,
    id: NonZeroU64,
    outcome: Outcome,
}

impl Response {
    /// Decodes one response frame.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid message or unsupported version.
    pub fn decode(frame: &[u8]) -> Result<Self, WireError> {
        Ok(serde_json::from_slice(frame)?)
    }

    /// Returns an outcome after checking its session request ID and kind.
    ///
    /// # Errors
    ///
    /// Returns an error for an unrelated reply or incompatible outcome.
    pub fn correlate(self, request: &Request) -> Result<Outcome, WireError> {
        if self.id != request.id {
            return Err(WireError::Uncorrelated);
        }

        match (&request.operation, &self.outcome) {
            (
                Operation::Start { .. } |
                Operation::Load { .. } |
                Operation::Destroy { .. } |
                Operation::Reconcile { .. } |
                Operation::BeginExecution { .. },
                Outcome::Ack,
            ) |
            (
                Operation::Execute { .. } | Operation::PollExecution { .. },
                Outcome::Result { .. },
            ) |
            (Operation::PollExecution { .. }, Outcome::Pending) |
            (Operation::Status { .. }, Outcome::Status { .. }) |
            (
                Operation::Inspect { .. } | Operation::StartRecoverable { .. },
                Outcome::Identity { .. },
            ) |
            (_, Outcome::Error { .. }) => Ok(self.outcome),
            _ => Err(WireError::UnexpectedOutcome),
        }
    }
}

/// A safe category of protocol construction or validation failure.
#[derive(Debug, Error)]
pub enum WireError {
    /// A frame could not be encoded or decoded.
    #[error("invalid execution protocol frame")]
    Codec(#[from] serde_json::Error),
    /// A request or response used an unsupported protocol version.
    #[error("unsupported execution protocol version")]
    UnsupportedVersion,
    /// The name was empty, too long or contained forbidden characters.
    #[error("invalid runtime name")]
    InvalidName,
    /// The generation identifier was not a version 4 UUID.
    #[error("invalid worker generation")]
    InvalidWorkerId,
    /// A reservation requires host CPU and memory, and VRAM requires a GPU.
    #[error("invalid resource requirements")]
    InvalidResources,
    /// The response was unrelated to the pending request.
    #[error("execution response correlation failed")]
    Uncorrelated,
    /// The response used an outcome that does not apply to the operation.
    #[error("unexpected outcome for execution operation")]
    UnexpectedOutcome,
}

impl From<ModelError> for WireError {
    fn from(error: ModelError) -> Self {
        match error {
            ModelError::InvalidName => Self::InvalidName,
            ModelError::InvalidResources => Self::InvalidResources,
            ModelError::InvalidWorkerId => Self::InvalidWorkerId,
        }
    }
}
