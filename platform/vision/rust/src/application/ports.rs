//! Scientific execution and durable publication ports owned by Vision.

use std::future::Future;

use chrono::{DateTime, Utc};
use serde_json::{Map, Value};
use thiserror::Error;
use uuid::Uuid;
use vision_orchestration::model::{
    Affinity, ProfileId, Requirements, RuntimeName,
};

use crate::gol::BrokerDeliveryError;
use crate::publication::{PublicationId, ResourceClass};

/// Evidence about a failed runtime dispatch.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum RuntimeDispatchError {
    /// No reservation was admitted because the queue or budget was full.
    #[error("scientific runtime is saturated")]
    Backpressure,
    /// The runtime rejected admission or has confirmed the operation ceased.
    #[error("scientific runtime unavailable")]
    Unavailable,
    /// The deadline elapsed and the runtime confirmed execution ceased.
    #[error("scientific execution deadline exceeded")]
    DeadlineExceeded,
    /// A runtime failure leaves the operation's physical state unknown.
    #[error("scientific execution cessation is unconfirmed")]
    CessationUnconfirmed,
}

/// Host-owned port for executing an admitted scientific invocation.
///
/// Cancelling the caller withdraws queued invocations. If native work has
/// already started, the runtime retains its reservation until work settles or
/// it obtains generation-specific cessation evidence.
pub trait ScientificRuntime: Send + Sync {
    /// Submits an admitted invocation according to the host's runtime binding.
    ///
    /// # Errors
    ///
    /// Reports whether a failed execution is known to have ceased. Unknown
    /// executions are left to reconciliation and are ineligible for a retry
    /// here.
    fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> impl Future<Output = Result<Map<String, Value>, RuntimeDispatchError>> + Send;

    /// Executes a capability through a dedicated, artifact-verified plugin
    /// runtime. The input is the constrained host projection.
    ///
    /// # Errors
    ///
    /// Refuses execution until the implementation verifies the selected
    /// artifact, separation from host credentials, and runtime confinement.
    /// A loss of cessation evidence is reported as an uncertain dispatch.
    fn execute_plugin(
        &self,
        _affinity: Affinity,
        _requirements: Requirements,
        _entrypoint: RuntimeName,
        _approved_artifact_sha256: &str,
        _input: Map<String, Value>,
    ) -> impl Future<Output = Result<Map<String, Value>, RuntimeDispatchError>> + Send
    {
        async { Err(RuntimeDispatchError::Unavailable) }
    }
}

/// Destination selected by orchestration policy for a durable event.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum WorkerDestination {
    /// An inference result.
    Results,
    /// A deterministic processing transition.
    Lineage,
    /// The result of a permanently failed attempt.
    DeadLetter,
    /// A routed successor or the next bounded attempt.
    Commands(ResourceClass),
}

/// Broker event metadata owned by the controller.
pub struct WorkerPublication {
    /// The topic family and, for commands, its resource lane.
    pub destination: WorkerDestination,
    /// Stable broker key used to correlate replays.
    pub key: Uuid,
    /// The original causal correlation.
    pub correlation_id: Uuid,
    /// The existing pipeline event encoded as JSON.
    pub payload: Value,
}

/// Whether the broker confirmed failure or delivery could have occurred.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum BrokerFailure {
    /// The broker rejected delivery.
    #[error("worker event delivery rejected")]
    Rejected,
    /// The broker did not confirm delivery before the configured deadline.
    #[error("worker event delivery is unconfirmed")]
    Unconfirmed,
}

impl BrokerDeliveryError for BrokerFailure {
    fn is_confirmed_rejection(&self) -> bool {
        *self == Self::Rejected
    }
}

/// Host-owned publication port. Implementations retain the broker send
/// through its completion and apply the trusted publication headers.
pub trait EventPublisher: Send + Sync {
    /// Publishes an event under an already-held GOL permit.
    ///
    /// # Errors
    ///
    /// Reports rejected or unconfirmed sends without returning event contents.
    /// The configured confirmation deadline must fit Gateway's permit
    /// lifetime.
    fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> impl Future<Output = Result<(), BrokerFailure>> + Send;
}

/// Compatibility name for the durable event publication port.
pub use EventPublisher as CommandPublisher;

/// Supplies wall time for retry scheduling, independently of storage fencing.
pub trait Clock: Send + Sync {
    /// Returns the current timestamp used to compute a due date.
    fn now(&self) -> DateTime<Utc>;
}

/// Checks that the requested immutable artifact is approved for the profile.
/// The runtime adapter also verifies the loaded executable before starting it.
pub trait ArtifactVerifier: Send + Sync {
    /// Accepts only the exact trusted deployment approval for this profile.
    fn approves(&self, profile: &ProfileId, digest: &str) -> bool;
}
