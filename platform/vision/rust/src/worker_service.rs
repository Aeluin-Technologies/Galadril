//! Owns the admitted inference command lifecycle across Gateway, ledger and
//! runtime.

use std::future::Future;
use std::time::Duration;

use chrono::Utc;
use galadril_telemetry::contract::{
    ErrorCode, VisionPhase, emit_vision_step_failed,
};
use serde_json::{Map, Value};
use thiserror::Error;
use tokio::time::{Instant, sleep};
use uuid::Uuid;
use vision_orchestration::pool::{ExecutionError, LocalOrchestrator};
use vision_orchestration::supervisor::{Affinity, LifecycleError};
use vision_orchestration::wire::{Requirements, RuntimeName, WireError};

use crate::admission::{
    AdmissionError, AdmittedCommand, PipelineCommand, admit_command,
};
use crate::command_input::CommandInputDigest;
use crate::gol::{
    AdmittedGolCommand, BrokerDeliveryError, CheckpointCommand,
    CommandAdmission, GolError, GolExecutionContract, GolHandoff,
    GolPublicationGate, GolPublishError, GolTransferScope,
    NativeRecoveryRequest,
};
use crate::ingress::DispatchError;
use crate::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionDiagnostic,
    ExecutionLease, ExecutionLedger, FailureDisposition, LeaseDuration,
    LedgerError, NativeRecoveryCandidate, PersistedFailure,
    PreparedNativeRecovery, ResultWire, VerifiedNativeRecovery,
};
use crate::publication::{
    Publication, PublicationCatalog, PublicationId, ResourceClass,
    RoutingStrategy, StepKind, StepRoute,
};

#[path = "worker_service_native.rs"]
mod native;
pub use native::NativeBinding;

#[path = "worker_service_extensions.rs"]
mod extensions;
use extensions::{
    CausalStatus, PluginCapability, hipporag2_projection,
    validate_causal_receipt,
};

#[path = "worker_service_slm.rs"]
mod slm;
use slm::SlmAuthority;

#[path = "worker_service_regex.rs"]
mod regex;
use regex::RegexAuthority;

#[path = "worker_service_wire.rs"]
mod wire;
use wire::{ResultEvent, ScientificOutcome, command_payload, lineage_event};

/// A worker profile pinned by the operator to one scientific step.
pub struct ScientificBinding {
    publication: PublicationId,
    step: RuntimeName,
    profile: RuntimeName,
    requirements: Requirements,
    kind: ScientificStep,
}

enum ScientificStep {
    Inference,
    ReadOnlyResolution,
    TransactionalSink,
    Journaled(JournaledStep),
    PluginAlgorithm(PluginCapability),
    RegexRoute(RegexAuthority),
    SlmRoute(SlmAuthority),
}

#[derive(Clone, Copy)]
enum JournaledStep {
    Causal,
    Identity,
    HippoRag2,
}

impl JournaledStep {
    const fn unconfirmed(self) -> WorkerServiceError {
        match self {
            Self::Causal => WorkerServiceError::CausalCommitUnconfirmed,
            Self::Identity => WorkerServiceError::IdentityCommitUnconfirmed,
            Self::HippoRag2 => WorkerServiceError::HippoRag2CommitUnconfirmed,
        }
    }
}

impl ScientificBinding {
    /// Associates an inference profile with one immutable route and
    /// allocation.
    #[must_use]
    pub const fn new(
        publication: PublicationId,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Self {
        Self {
            publication,
            step,
            profile,
            requirements,
            kind: ScientificStep::Inference,
        }
    }

    /// Associates a profile with built-in vector resolution.
    ///
    /// The scientific worker independently verifies that the pinned
    /// configuration disables LI-ESKG before preparing the profile.
    #[must_use]
    pub const fn read_only_resolution(
        publication: PublicationId,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Self {
        Self {
            publication,
            step,
            profile,
            requirements,
            kind: ScientificStep::ReadOnlyResolution,
        }
    }

    /// Binds the LI-ESKG worker to tenant-owned fenced identity state.
    ///
    /// The worker must commit its exact resolution result with any catalogue
    /// changes. Rust validates and publishes only that committed result.
    #[must_use]
    pub const fn identity_resolution(
        publication: PublicationId,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Self {
        Self {
            publication,
            step,
            profile,
            requirements,
            kind: ScientificStep::Journaled(JournaledStep::Identity),
        }
    }

    /// Associates a profile with built-in, transaction-fenced persistence.
    ///
    /// The runtime must use the active Rust lease capability in the same
    /// transaction as the graph, vector, and outbox writes.
    #[must_use]
    pub const fn transactional_sink(
        publication: PublicationId,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Self {
        Self {
            publication,
            step,
            profile,
            requirements,
            kind: ScientificStep::TransactionalSink,
        }
    }

    /// Binds the shipped HippoRAG2 sink to one fenced publication stage.
    ///
    /// The successful result comes from the evidence transaction's receipt.
    ///
    /// # Errors
    ///
    /// Rejects different capabilities, step kinds or versions.
    pub fn hipporag2_sink(
        publication: &Publication,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Result<Self, WorkerServiceError> {
        publication
            .step(step.as_str())
            .filter(|route| hipporag2_route(route))
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        Ok(Self {
            publication: publication.identity().clone(),
            step,
            profile,
            requirements,
            kind: ScientificStep::Journaled(JournaledStep::HippoRag2),
        })
    }

    /// Binds the built-in causal kernel to a lease-fenced scientific worker.
    #[must_use]
    pub const fn causal(
        publication: PublicationId,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Self {
        Self {
            publication,
            step,
            profile,
            requirements,
            kind: ScientificStep::Journaled(JournaledStep::Causal),
        }
    }

    /// Binds an immutable published plugin to a deployment-approved artifact.
    ///
    /// The caller must provision an isolated plugin runtime in this profile
    /// and verify the loaded executable against the approved digest. The
    /// profile must not use a privileged scientific interpreter.
    ///
    /// # Errors
    ///
    /// Rejects a missing or inconsistent capability, digest or projection.
    pub fn plugin_algorithm(
        publication: &Publication,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
        approved_artifact_sha256: &str,
    ) -> Result<Self, WorkerServiceError> {
        let route = publication
            .step(step.as_str())
            .filter(|route| route.kind() == StepKind::Algorithm)
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let capability = PluginCapability::compile(
            publication,
            route,
            approved_artifact_sha256,
        )?;
        Ok(Self {
            publication: publication.identity().clone(),
            step,
            profile,
            requirements,
            kind: ScientificStep::PluginAlgorithm(capability),
        })
    }

    /// Binds the approved Python regex classifier to a published route.
    ///
    /// The worker executes the pinned pattern. Rust validates and applies
    /// its decision using the original admitted command.
    ///
    /// # Errors
    ///
    /// Rejects unsupported strategies, plugin capabilities, or invalid
    /// configured branch labels and input fields.
    pub fn regex_route(
        publication: &Publication,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Result<Self, WorkerServiceError> {
        let route = publication
            .step(step.as_str())
            .filter(|route| {
                route.kind() == StepKind::Route &&
                    route.routing() == Some(RoutingStrategy::Regex) &&
                    route.capability_id().is_none()
            })
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let authority = RegexAuthority::compile(route)
            .map_err(|_| WorkerServiceError::InvalidNativeRoute)?;

        Ok(Self {
            publication: publication.identity().clone(),
            step,
            profile,
            requirements,
            kind: ScientificStep::RegexRoute(authority),
        })
    }

    /// Binds the approved Scribe classifier to an immutable published route.
    ///
    /// The worker sends a minimized Scribe request under the live Gateway
    /// transfer permit. Rust checks the proposal and selects the broker edges.
    ///
    /// # Errors
    ///
    /// Rejects unsupported strategies, plugin bindings, and invalid model
    /// aliases or fallback declarations.
    pub fn slm_route(
        publication: &Publication,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
    ) -> Result<Self, WorkerServiceError> {
        let route = publication
            .step(step.as_str())
            .filter(|route| {
                route.kind() == StepKind::Route &&
                    route.routing() == Some(RoutingStrategy::Slm) &&
                    route.capability_id().is_none()
            })
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let authority = SlmAuthority::compile(route)?;
        Ok(Self {
            publication: publication.identity().clone(),
            step,
            profile,
            requirements,
            kind: ScientificStep::SlmRoute(authority),
        })
    }

    fn decode_result(
        &self,
        admitted: &AdmittedCommand<'_>,
        reply: Map<String, Value>,
    ) -> ScientificOutcome {
        let invalid = || {
            ScientificOutcome::diagnostic(
                ErrorCode::InvalidResult,
                VisionPhase::Result,
            )
        };
        let original = admitted.command().payload();
        match (&self.kind, serde_json::from_value(Value::Object(reply))) {
            (
                ScientificStep::RegexRoute(authority),
                Ok(ScientificOutcome::Completed { output }),
            ) => authority
                .project(original, output)
                .map(|output| ScientificOutcome::Completed { output })
                .unwrap_or_else(|_| invalid()),
            (
                ScientificStep::PluginAlgorithm(capability),
                Ok(ScientificOutcome::Completed { output }),
            ) => capability
                .project(original, output)
                .map(|output| ScientificOutcome::Completed { output })
                .unwrap_or_else(|_| invalid()),
            (
                ScientificStep::SlmRoute(authority),
                Ok(ScientificOutcome::Completed { output }),
            ) => authority
                .project(admitted.step(), original, output)
                .map(|output| ScientificOutcome::Completed { output })
                .unwrap_or_else(|_| invalid()),
            (_, Ok(outcome)) => outcome,
            (_, Err(_)) => invalid(),
        }
    }

    fn is_fenced(&self) -> bool {
        matches!(
            self.kind,
            ScientificStep::TransactionalSink | ScientificStep::Journaled(_)
        )
    }

    fn affinity(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<Affinity, WorkerServiceError> {
        let publication = admitted.publication().identity();
        let step = admitted.step();
        if publication != &self.publication || step.id() != self.step.as_str()
        {
            return Err(WorkerServiceError::UnsupportedStep);
        }

        let model = match (&self.kind, step.kind()) {
            (ScientificStep::Inference, StepKind::Inference) => {
                step.model().ok_or(WorkerServiceError::UnsupportedStep)?
            },
            (
                ScientificStep::ReadOnlyResolution |
                ScientificStep::Journaled(JournaledStep::Identity),
                StepKind::Resolve,
            ) |
            (ScientificStep::TransactionalSink, StepKind::Sink)
                if step.capability_id().is_none() =>
            {
                "no-model"
            },
            (
                ScientificStep::Journaled(JournaledStep::Causal),
                StepKind::Causal,
            ) if step.capability_id().is_none() => "no-model",
            (
                ScientificStep::PluginAlgorithm(capability),
                StepKind::Algorithm,
            ) if capability.matches(admitted.publication(), step) => {
                "no-model"
            },
            (ScientificStep::RegexRoute(_), StepKind::Route)
                if step.routing() == Some(RoutingStrategy::Regex) &&
                    step.capability_id().is_none() =>
            {
                "no-model"
            },
            (
                ScientificStep::Journaled(JournaledStep::HippoRag2),
                StepKind::Sink,
            ) if hipporag2_route(step) => "no-model",
            (ScientificStep::SlmRoute(_), StepKind::Route)
                if step.routing() == Some(RoutingStrategy::Slm) &&
                    step.capability_id().is_none() =>
            {
                "no-model"
            },
            _ => return Err(WorkerServiceError::UnsupportedStep),
        };
        let route =
            format!("{}/{}", publication.execution_identity(), step.id());
        let binding = Uuid::new_v5(&Uuid::NAMESPACE_OID, route.as_bytes());
        Ok(Affinity::new(
            RuntimeName::try_from(publication.tenant_id())?,
            RuntimeName::try_from(binding.to_string())?,
            self.profile.clone(),
            RuntimeName::try_from(model)?,
        ))
    }
}

/// Operator-selected execution limited to an exact published step.
#[derive(Clone, Copy)]
pub enum WorkerBinding<'a> {
    /// An admitted runtime and allocation for a scientific step.
    Scientific(&'a ScientificBinding),
    /// A compiled native step requiring no scientific runtime.
    Native(&'a NativeBinding),
}

impl<'a> From<&'a ScientificBinding> for WorkerBinding<'a> {
    fn from(binding: &'a ScientificBinding) -> Self {
        Self::Scientific(binding)
    }
}

impl<'a> From<&'a NativeBinding> for WorkerBinding<'a> {
    fn from(binding: &'a NativeBinding) -> Self {
        Self::Native(binding)
    }
}

impl<'a> WorkerBinding<'a> {
    fn select(
        self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<Work<'a>, WorkerServiceError> {
        match self {
            Self::Scientific(binding) => Ok(Work::Scientific {
                affinity: binding.affinity(admitted)?,
                binding,
            }),
            Self::Native(binding) => {
                binding.check(admitted)?;
                Ok(Work::Native(binding))
            },
        }
    }
}

enum Work<'a> {
    Scientific {
        binding: &'a ScientificBinding,
        affinity: Affinity,
    },
    Native(&'a NativeBinding),
}

struct VerifiedNativeWork<'a> {
    admitted: AdmittedCommand<'a>,
    transfer: GolTransferScope,
    binding: &'a NativeBinding,
    request: NativeRecoveryRequest<'a>,
    scope: VerifiedNativeRecovery,
}

impl Work<'_> {
    fn is_fenced(&self) -> bool {
        matches!(self, Self::Scientific { binding, .. } if binding.is_fenced())
    }
}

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

impl ScientificRuntime for LocalOrchestrator {
    async fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, RuntimeDispatchError> {
        Self::execute(self, affinity, requirements, entrypoint, input)
            .await
            .map_err(|error| match error {
                ExecutionError::Saturated |
                ExecutionError::Admission(
                    LifecycleError::GlobalBudget |
                    LifecycleError::TenantBudget |
                    LifecycleError::WorkerLimit,
                ) => RuntimeDispatchError::Backpressure,
                other if other.deadline_exceeded() => {
                    RuntimeDispatchError::DeadlineExceeded
                },
                other if other.cessation_confirmed() => {
                    RuntimeDispatchError::Unavailable
                },
                _ => RuntimeDispatchError::CessationUnconfirmed,
            })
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
pub trait CommandPublisher: Send + Sync {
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

/// The broker may acknowledge a command only after its publications settle.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DeliveryOutcome {
    /// A newly computed result and its associated publications completed.
    Completed,
    /// A previously committed result and associated publications were
    /// replayed.
    Replayed,
    /// The durable retry or terminal failure publications completed.
    FailurePublished,
}

/// Failure of one admitted command delivery, with no private event data.
#[derive(Debug, Error)]
pub enum WorkerServiceError {
    /// The lease renewal interval must be smaller than the lease duration.
    #[error("invalid worker service renewal interval")]
    InvalidRenewal,
    /// No approved native or scientific binding matches this step.
    #[error("worker service does not support this step")]
    UnsupportedStep,
    /// The published filter does not satisfy the native predicate schema.
    #[error("invalid published native filter")]
    InvalidNativeFilter,
    /// The published route has invalid parameters or branch labels.
    #[error("invalid published native route")]
    InvalidNativeRoute,
    /// The native filter task did not return a result.
    #[error("native filter task failed")]
    NativeTask,
    /// The command conflicts with the trusted broker coordinates or snapshot.
    #[error(transparent)]
    Admission(#[from] AdmissionError),
    /// The exact route could not be authorized to access the ledger.
    #[error(transparent)]
    Authorization(#[from] GolError),
    /// The claim or fenced write did not complete.
    #[error(transparent)]
    Ledger(#[from] LedgerError),
    /// A runtime name could not be derived from the trusted binding.
    #[error(transparent)]
    Wire(#[from] WireError),
    /// The publication graph could not route the result.
    #[error(transparent)]
    Routing(#[from] DispatchError),
    /// Another worker holds a live lease for this command.
    #[error("command execution already in progress")]
    InProgress,
    /// The result did not match the admitted scope or worker result schema.
    #[error("invalid scientific result")]
    InvalidResult,
    /// A persisted retry could not be matched to the published policy.
    #[error("invalid durable retry decision")]
    InvalidRetry,
    /// Admission was deferred without consuming a business attempt.
    #[error("scientific runtime is saturated")]
    Backpressure,
    /// Runtime work may still be active and cannot be retried immediately.
    #[error("scientific execution cessation is unconfirmed")]
    CessationUnconfirmed,
    /// The sink returned without a confirmed disposition of its database
    /// writes.
    #[error("sink effect commit is unconfirmed")]
    SinkCommitUnconfirmed,
    /// Causal completion requires an exact durable effect receipt.
    #[error("causal effect commit is unconfirmed")]
    CausalCommitUnconfirmed,
    /// The identity worker returned without an atomic resolution result.
    #[error("identity outcome commit is unconfirmed")]
    IdentityCommitUnconfirmed,
    /// Evidence indexing lacks an exact committed journal receipt.
    #[error("HippoRAG2 effect commit is unconfirmed")]
    HippoRag2CommitUnconfirmed,
    /// A fresh Gateway permit or confirmed broker publication was unavailable.
    #[error(transparent)]
    Publish(#[from] GolPublishError<BrokerFailure>),
}

/// Coordinates native steps, scientific execution and fenced persistence.
///
/// The caller owns command acknowledgement. Partial publication can be
/// replayed from the ledger with stable event IDs and fresh GOL permits.
pub struct WorkerService<L, R, P> {
    ledger: L,
    runtime: R,
    publisher: P,
    gate: GolPublicationGate,
    renew_every: Duration,
}

impl<L: ExecutionLedger, R: ScientificRuntime, P: CommandPublisher>
    WorkerService<L, R, P>
{
    /// Configures the service using the same lease duration as the ledger.
    ///
    /// # Errors
    ///
    /// Refuses a zero interval or one exceeding half of the configured lease.
    pub fn new(
        ledger: L,
        runtime: R,
        publisher: P,
        gate: GolPublicationGate,
        lease_duration: LeaseDuration,
        renew_every: Duration,
    ) -> Result<Self, WorkerServiceError> {
        let lease = Duration::from_secs(
            lease_duration.seconds().unsigned_abs().into(),
        );
        if renew_every.is_zero() || renew_every > lease / 2 {
            return Err(WorkerServiceError::InvalidRenewal);
        }

        Ok(Self {
            ledger,
            runtime,
            publisher,
            gate,
            renew_every,
        })
    }

    /// Returns the runtime so its owner can join workers during shutdown.
    #[must_use]
    pub fn into_runtime(self) -> R {
        self.runtime
    }

    /// Processes one broker command admitted to the exact publication and
    /// lane.
    ///
    /// On cancellation the broker delivery remains pending. The runtime
    /// adapter retains its reservation until native work settles. Only the
    /// active ledger fence can commit an outcome, and each actual broker send
    /// holds a fresh Gateway permit. Gateway restores a signed checkpoint
    /// for the exact durable bytes before any completed replay is published.
    ///
    /// # Errors
    ///
    /// Live admission, ownership, result validation, or release can fail.
    /// In these cases the caller retains delivery for recovery.
    #[tracing::instrument(
        name = "vision.command.handle",
        skip_all,
        fields(
            resource_class = ?lane,
            messaging.message.id = %command.event_id(),
            galadril.error.code = tracing::field::Empty
        )
    )]
    pub async fn handle<'binding>(
        &self,
        catalogue: &PublicationCatalog,
        lane: ResourceClass,
        command: PipelineCommand,
        binding: impl Into<WorkerBinding<'binding>> + Send,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let admitted = admit_command(catalogue, &command, lane)?;
        if admitted.step().requires_resolver_input_attestation() {
            self.verify_resolver_entry(&admitted).await?;
            return Err(WorkerServiceError::UnsupportedStep);
        }
        let work = binding.into().select(&admitted)?;
        let scope =
            transfer_scope(admitted.publication(), admitted.step(), &command)?;
        let proof = command.lineage().ok_or(GolError::Denied)?;
        let checkpoint_command =
            CheckpointCommand::new(command.event_id(), proof)?;
        let scheduled_gol = if admitted.is_scheduled() {
            let scheduled_scope = transfer_scope(
                admitted.publication(),
                admitted.step(),
                &command,
            )?;
            Some(
                self.gate
                    .authorize_scheduled(
                        scheduled_scope,
                        proof,
                        command.event_id(),
                    )
                    .await?,
            )
        } else {
            None
        };
        let native_input = if matches!(work, Work::Native(_)) {
            let digest = CommandInputDigest::calculate(&command)?;
            self.gate
                .authorize_native_lookup(&scope, checkpoint_command, digest)
                .await?
                .map(|verified| (digest, verified))
        } else {
            self.gate
                .authorize_lookup(&scope, checkpoint_command)
                .await?;
            None
        };
        let execution = ExecutionCommand::new(
            command.identity().clone(),
            command.event_id(),
            command.correlation_id(),
            command.step_id(),
            command.attempt(),
        )?;
        let execution = if work.is_fenced() {
            execution.with_sink_lookup_payload(command.payload())?
        } else {
            execution
        };
        if let Some(result) = self.ledger.lookup_completed(&execution).await? {
            return self
                .replay_completed(admitted, scope, checkpoint_command, result)
                .await;
        }

        if let (Work::Native(binding), Some((input_digest, verified))) =
            (&work, native_input)
        {
            let capability = binding.preparation_capability();
            let native = VerifiedNativeWork {
                admitted,
                transfer: scope,
                binding,
                request: NativeRecoveryRequest {
                    command: checkpoint_command,
                    input_digest,
                    attempt: command.attempt(),
                    capability,
                },
                scope: VerifiedNativeRecovery::from_gateway(
                    &execution, capability, verified,
                )?,
            };
            return self.handle_verified_native(&execution, native).await;
        }

        let gol = if let Some(gol) = scheduled_gol {
            gol
        } else {
            self.gate
                .authorize_before_claim(
                    scope,
                    CommandAdmission::Lineage {
                        proof,
                        command_id: command.event_id(),
                    },
                )
                .await?
        };
        let execution = if work.is_fenced() {
            execution.with_sink_scope(gol.admission(), command.payload())?
        } else {
            execution
        };
        match self.ledger.claim(&execution).await? {
            Claim::InProgress => Err(WorkerServiceError::InProgress),
            Claim::Completed(result) => {
                let scope = transfer_scope(
                    admitted.publication(),
                    admitted.step(),
                    &command,
                )?;
                self.replay_completed(
                    admitted,
                    scope,
                    checkpoint_command,
                    result,
                )
                .await
            },
            Claim::Failed(failure) => {
                let attempt = u32::try_from(failure.attempt())
                    .map_err(|_| WorkerServiceError::InvalidRetry)?;
                let delivery = Delivery { admitted, gol };
                self.replay_failure(&delivery, failure, attempt).await?;
                Ok(DeliveryOutcome::FailurePublished)
            },
            Claim::Acquired(lease) => {
                let delivery = Delivery { admitted, gol };
                self.execute_claim(&delivery, lease, work, checkpoint_command)
                    .await
            },
        }
    }

    async fn verify_resolver_entry(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<(), WorkerServiceError> {
        let command = admitted.command();
        let publication = admitted.publication();
        let step = admitted.step();
        let source = command
            .attributes()
            .get("source_id")
            .and_then(Value::as_str)
            .and_then(|id| publication.source(id));
        if admitted.is_scheduled() ||
            !source.is_some_and(|source| {
                source
                    .entry_steps()
                    .iter()
                    .any(|entry| entry == command.step_id())
            })
        {
            return Err(GolError::Denied.into());
        }

        let proof = command.lineage().ok_or(GolError::Denied)?;
        let scope = transfer_scope(publication, step, command)?;
        let checkpoint_command =
            CheckpointCommand::new(command.event_id(), proof)?;
        let digest = CommandInputDigest::calculate(command)?;
        self.gate
            .authorize_native_lookup(&scope, checkpoint_command, digest)
            .await?
            .ok_or(GolError::Denied)?;
        Ok(())
    }

    async fn replay_completed(
        &self,
        admitted: AdmittedCommand<'_>,
        scope: GolTransferScope,
        command: CheckpointCommand<'_>,
        stored: CompletedResult,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let checkpoint = stored.checkpoint().ok_or(GolError::Denied)?;
        let gol = self
            .gate
            .restore_checkpoint(
                scope,
                command,
                stored.wire().digest(),
                checkpoint,
            )
            .await?;
        let result = ResultEvent::replay(&admitted, stored.wire().decode()?)?;
        let successors = result.successors(&admitted)?;
        let delivery = Delivery { admitted, gol };
        self.publish_result(&delivery, result, successors).await?;
        Ok(DeliveryOutcome::Replayed)
    }

    async fn execute_claim(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        work: Work<'_>,
        command: CheckpointCommand<'_>,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        // A legacy handoff carries no digest of the broker payload. Keep
        // its prepared wire bound to its original admission.
        if let Some(wire) = self
            .ledger
            .prepared_completion(&lease, delivery.gol.admission())
            .await?
        {
            let result =
                ResultEvent::replay(&delivery.admitted, wire.decode()?)?;
            return self
                .seal_result(delivery, lease, command, result, wire)
                .await;
        }

        let lease = self.start_claim_execution(delivery, lease).await?;
        self.ledger.renew(&lease).await?;
        let started = Instant::now();
        let outcome = match work {
            Work::Scientific { binding, affinity } => match &binding.kind {
                ScientificStep::TransactionalSink => {
                    self.run_sink(delivery, binding, affinity, &lease).await
                },
                ScientificStep::Journaled(journaled) => {
                    self.run_journaled(
                        delivery, binding, affinity, *journaled, &lease,
                    )
                    .await
                },
                _ => {
                    self.run_scientific(delivery, binding, affinity, &lease)
                        .await
                },
            },
            Work::Native(binding) => binding
                .execute(delivery.command().payload())
                .await
                .map(|output| ScientificOutcome::Completed { output }),
        };
        let result = match outcome {
            Err(WorkerServiceError::Backpressure) => {
                let diagnostic = ExecutionDiagnostic::new(
                    ErrorCode::Unavailable,
                    VisionPhase::Dispatch,
                );
                self.ledger.defer(lease, diagnostic).await?;
                return Err(WorkerServiceError::Backpressure);
            },
            Err(error) => return Err(error),

            Ok(ScientificOutcome::Completed { output }) => {
                match ResultEvent::completed(
                    delivery.command(),
                    started.elapsed(),
                    output,
                ) {
                    Ok(result) => result,
                    Err(WorkerServiceError::InvalidResult) => {
                        let diagnostic = ExecutionDiagnostic::new(
                            ErrorCode::InvalidResult,
                            VisionPhase::Result,
                        );
                        return self
                            .record_failure(
                                delivery,
                                lease,
                                ErrorCode::InvalidResult,
                                diagnostic,
                            )
                            .await;
                    },
                    Err(error) => return Err(error),
                }
            },
            Ok(ScientificOutcome::CommittedCausalFailure) => {
                let diagnostic = ExecutionDiagnostic::new(
                    ErrorCode::Internal,
                    VisionPhase::Handler,
                );
                self.ledger.fail_committed_causal(lease, diagnostic).await?;
                self.publish_failure(
                    delivery,
                    delivery.command().attempt(),
                    FailureDisposition::Terminal,
                    diagnostic,
                )
                .await?;
                return Ok(DeliveryOutcome::FailurePublished);
            },
            Ok(ScientificOutcome::Failed { failure }) => {
                return self
                    .record_failure(
                        delivery,
                        lease,
                        failure.code(),
                        failure.diagnostic(),
                    )
                    .await;
            },
        };

        let wire = ResultWire::new(result.body())?;
        self.seal_result(delivery, lease, command, result, wire)
            .await
    }

    async fn handle_verified_native(
        &self,
        execution: &ExecutionCommand,
        native: VerifiedNativeWork<'_>,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let lease = match self.ledger.claim(execution).await? {
            Claim::InProgress => return Err(WorkerServiceError::InProgress),
            Claim::Completed(result) => {
                return self
                    .replay_completed(
                        native.admitted,
                        native.transfer,
                        native.request.command,
                        result,
                    )
                    .await;
            },
            Claim::Failed(failure) => {
                let admission = self
                    .resume_native(native.transfer, &native.admitted)
                    .await?;
                let delivery = Delivery {
                    admitted: native.admitted,
                    gol: admission,
                };
                let attempt = u32::try_from(failure.attempt())
                    .map_err(|_| WorkerServiceError::InvalidRetry)?;
                self.replay_failure(&delivery, failure, attempt).await?;
                return Ok(DeliveryOutcome::FailurePublished);
            },
            Claim::Acquired(lease) => lease,
        };

        match self
            .ledger
            .prepared_native_recovery(&lease, &native.scope)
            .await?
        {
            NativeRecoveryCandidate::Authorized(candidate) => {
                let result = ResultEvent::replay(
                    &native.admitted,
                    candidate.wire().decode()?,
                )?;
                let output = native
                    .binding
                    .execute(native.admitted.command().payload())
                    .await?;
                let expected = result
                    .body()
                    .get("output")
                    .ok_or(WorkerServiceError::InvalidResult)?;
                if serde_json::to_vec(expected)
                    .map_err(|_| WorkerServiceError::InvalidResult)? !=
                    serde_json::to_vec(&output)
                        .map_err(|_| WorkerServiceError::InvalidResult)?
                {
                    return Err(WorkerServiceError::InvalidResult);
                }
                self.release_native_candidate(
                    native, lease, candidate, result,
                )
                .await?;
                Ok(DeliveryOutcome::Replayed)
            },
            NativeRecoveryCandidate::Legacy { input_bound } => {
                self.finish_legacy_native(native, lease, input_bound).await
            },
            NativeRecoveryCandidate::Missing => {
                self.execute_native_first(native, lease).await
            },
        }
    }

    async fn resume_native(
        &self,
        scope: GolTransferScope,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<AdmittedGolCommand, WorkerServiceError> {
        let command = admitted.command();
        let proof = command.lineage().ok_or(GolError::Denied)?;
        Ok(self
            .gate
            .authorize_before_claim(
                scope,
                CommandAdmission::Lineage {
                    proof,
                    command_id: command.event_id(),
                },
            )
            .await?)
    }

    async fn finish_legacy_native(
        &self,
        native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
        input_bound: bool,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let gol = self
            .resume_native(native.transfer, &native.admitted)
            .await?;
        let evidence = native.scope.bind_admission(gol.admission())?;
        let wire = if input_bound {
            self.ledger
                .prepared_native_completion(&lease, &evidence)
                .await?
                .filter(|candidate| candidate.same_admission())
                .map(|candidate| candidate.into_wire())
        } else {
            self.ledger
                .prepared_completion(&lease, gol.admission())
                .await?
        }
        .ok_or(LedgerError::ScopeConflict)?;
        let result = ResultEvent::replay(&native.admitted, wire.decode()?)?;
        let successors = result.successors(&native.admitted)?;
        let checkpoint = self
            .gate
            .issue_checkpoint(&gol, native.request.command, wire.digest())
            .await?;
        if input_bound {
            self.ledger
                .complete_native(lease, &wire, checkpoint.as_str(), &evidence)
                .await?;
        } else {
            self.ledger
                .complete(lease, &wire, checkpoint.as_str())
                .await?;
        }
        let delivery = Delivery {
            admitted: native.admitted,
            gol,
        };
        self.publish_result(&delivery, result, successors).await?;
        Ok(DeliveryOutcome::Replayed)
    }

    async fn execute_native_first(
        &self,
        mut native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let gol = self
            .resume_native(native.transfer, &native.admitted)
            .await?;
        let contract = GolExecutionContract::from_parameters(
            native.admitted.step().parameters(),
        )?;
        self.gate.authorize_execution(&gol, &contract).await?;
        self.ledger.renew(&lease).await?;
        let command = native.admitted.command();
        let event = lineage_event(command, "running", command.attempt(), None);
        let publication =
            self.gate.publish_native_running(&gol, native.request, || {
                self.publisher.publish(command.identity(), event)
            });
        let authorization = self.while_leased(&lease, publication).await??;
        let started = Instant::now();
        let output = native.binding.execute(command.payload()).await?;
        let result =
            ResultEvent::completed(command, started.elapsed(), output)?;
        let candidate = PreparedNativeRecovery {
            wire: ResultWire::new(result.body())?,
            authorization,
        };
        let evidence = native.scope.bind_admission(gol.admission())?;
        self.ledger
            .stage_native_recovery(&lease, &candidate, &evidence)
            .await?;
        native.transfer = gol.into_scope();
        self.release_native_candidate(native, lease, candidate, result)
            .await?;
        Ok(DeliveryOutcome::Completed)
    }

    async fn release_native_candidate(
        &self,
        native: VerifiedNativeWork<'_>,
        lease: ExecutionLease,
        candidate: PreparedNativeRecovery,
        result: ResultEvent,
    ) -> Result<(), WorkerServiceError> {
        let successors = result.successors(&native.admitted)?;
        let hash = candidate.wire().digest();
        let checkpoint = self
            .gate
            .seal_native(
                &native.transfer,
                native.request,
                hash,
                candidate.authorization(),
            )
            .await?;
        self.ledger
            .complete_native_recovery(
                lease,
                &candidate,
                checkpoint.as_str(),
                &native.scope,
            )
            .await?;
        let gol = self
            .gate
            .restore_checkpoint(
                native.transfer,
                native.request.command,
                hash,
                checkpoint.as_str(),
            )
            .await?;
        let delivery = Delivery {
            admitted: native.admitted,
            gol,
        };
        self.publish_result(&delivery, result, successors).await
    }

    async fn seal_result(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        command: CheckpointCommand<'_>,
        result: ResultEvent,
        wire: ResultWire,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let successors = result.successors(&delivery.admitted)?;
        self.ledger
            .stage_completion(&lease, &wire, delivery.gol.admission())
            .await?;
        let checkpoint = self
            .gate
            .issue_checkpoint(&delivery.gol, command, wire.digest())
            .await?;
        self.ledger
            .complete(lease, &wire, checkpoint.as_str())
            .await?;
        self.publish_result(delivery, result, successors).await?;
        Ok(DeliveryOutcome::Completed)
    }

    async fn start_claim_execution(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
    ) -> Result<ExecutionLease, WorkerServiceError> {
        if let Err(error) = self.start_execution(delivery).await {
            let code = if matches!(
                error,
                WorkerServiceError::Authorization(GolError::Denied)
            ) {
                ErrorCode::AccessDenied
            } else {
                ErrorCode::Unavailable
            };
            let diagnostic =
                ExecutionDiagnostic::new(code, VisionPhase::RunningLineage);
            if !lease.sink_effect_was_committed() {
                self.ledger.defer(lease, diagnostic).await?;
            }
            return Err(error);
        }
        Ok(lease)
    }

    async fn authorize_execution(
        &self,
        delivery: &Delivery<'_>,
    ) -> Result<(), WorkerServiceError> {
        let contract = GolExecutionContract::from_parameters(
            delivery.admitted.step().parameters(),
        )?;
        self.gate
            .authorize_execution(&delivery.gol, &contract)
            .await?;
        Ok(())
    }

    async fn start_execution(
        &self,
        delivery: &Delivery<'_>,
    ) -> Result<(), WorkerServiceError> {
        self.authorize_execution(delivery).await?;
        self.release(
            delivery,
            lineage_event(
                delivery.command(),
                "running",
                delivery.command().attempt(),
                None,
            ),
        )
        .await
    }

    async fn run_sink(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        if lease.sink_effect_was_committed() {
            return wire::committed_sink_outcome(delivery.command());
        }

        let outcome = self
            .run_scientific(delivery, binding, affinity, lease)
            .await;
        if matches!(
            outcome,
            Err(WorkerServiceError::Ledger(_) |
                WorkerServiceError::Backpressure)
        ) {
            return outcome;
        }

        let committed = self.ledger.sink_effect_committed(lease).await?;
        wire::sink_outcome(delivery.command(), outcome, committed)
    }

    async fn run_journaled(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        journaled: JournaledStep,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        if lease.sink_effect_was_committed() {
            return self
                .journaled_outcome(delivery.command(), lease, journaled)
                .await?
                .ok_or(journaled.unconfirmed());
        }

        let outcome = self
            .run_scientific(delivery, binding, affinity, lease)
            .await;
        if matches!(
            outcome,
            Err(WorkerServiceError::Ledger(_) |
                WorkerServiceError::Backpressure)
        ) {
            return outcome;
        }
        if let Some(committed) = self
            .journaled_outcome(delivery.command(), lease, journaled)
            .await?
        {
            return Ok(committed);
        }

        match (journaled, outcome) {
            (_, Ok(ScientificOutcome::Completed { .. })) => {
                Err(journaled.unconfirmed())
            },
            (
                JournaledStep::Identity,
                Ok(ScientificOutcome::Failed { failure }),
            ) if failure.code() == ErrorCode::ConcurrentConflict => {
                Err(WorkerServiceError::Backpressure)
            },
            (_, outcome) => outcome,
        }
    }

    async fn journaled_outcome(
        &self,
        command: &PipelineCommand,
        lease: &ExecutionLease,
        journaled: JournaledStep,
    ) -> Result<Option<ScientificOutcome>, WorkerServiceError> {
        match journaled {
            JournaledStep::Causal => self
                .ledger
                .effect_result(lease)
                .await?
                .map(|receipt| causal_outcome(command, receipt))
                .transpose(),
            JournaledStep::Identity => self
                .ledger
                .identity_output(lease)
                .await?
                .map(|output| wire::identity_outcome(command, output))
                .transpose(),
            JournaledStep::HippoRag2 => self
                .ledger
                .effect_result(lease)
                .await?
                .map(|receipt| {
                    hipporag2_projection(command.payload(), receipt)
                        .map(|output| ScientificOutcome::Completed { output })
                })
                .transpose(),
        }
    }

    async fn while_leased<T>(
        &self,
        lease: &ExecutionLease,
        work: impl Future<Output = T>,
    ) -> Result<T, LedgerError> {
        let renew = async {
            loop {
                sleep(self.renew_every).await;
                if let Err(error) = self.ledger.renew(lease).await {
                    break error;
                }
            }
        };
        tokio::select! {
            output = work => Ok(output),
            error = renew => Err(error),
        }
    }

    async fn run_scientific(
        &self,
        delivery: &Delivery<'_>,
        binding: &ScientificBinding,
        affinity: Affinity,
        lease: &ExecutionLease,
    ) -> Result<ScientificOutcome, WorkerServiceError> {
        let output = if let ScientificStep::PluginAlgorithm(capability) =
            &binding.kind
        {
            let execution = self.runtime.execute_plugin(
                affinity,
                binding.requirements,
                binding.step.clone(),
                capability.artifact_sha256(),
                capability.envelope(&delivery.admitted)?,
            );
            self.while_leased(lease, execution).await?
        } else {
            let input = if binding.is_fenced() {
                wire::fenced_command_payload(delivery, lease)?
            } else {
                command_payload(delivery)?
            };
            let execution = self.runtime.execute(
                affinity,
                binding.requirements,
                binding.step.clone(),
                input,
            );
            self.while_leased(lease, execution).await?
        };

        match output {
            Ok(object) => {
                Ok(binding.decode_result(&delivery.admitted, object))
            },
            Err(RuntimeDispatchError::Backpressure) => {
                Err(WorkerServiceError::Backpressure)
            },
            Err(RuntimeDispatchError::Unavailable) => {
                Ok(ScientificOutcome::diagnostic(
                    ErrorCode::Unavailable,
                    VisionPhase::Dispatch,
                ))
            },
            Err(RuntimeDispatchError::DeadlineExceeded) => {
                Ok(ScientificOutcome::diagnostic(
                    ErrorCode::DeadlineExceeded,
                    VisionPhase::Dispatch,
                ))
            },
            Err(RuntimeDispatchError::CessationUnconfirmed) => {
                Err(WorkerServiceError::CessationUnconfirmed)
            },
        }
    }

    async fn record_failure(
        &self,
        delivery: &Delivery<'_>,
        lease: ExecutionLease,
        code: ErrorCode,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<DeliveryOutcome, WorkerServiceError> {
        let attempt = delivery.command().attempt();
        let disposition =
            disposition(code, attempt, delivery.admitted.step().max_retries());
        self.ledger.fail(lease, diagnostic, disposition).await?;
        self.publish_failure(delivery, attempt, disposition, diagnostic)
            .await?;
        Ok(DeliveryOutcome::FailurePublished)
    }

    async fn replay_failure(
        &self,
        delivery: &Delivery<'_>,
        persisted: PersistedFailure,
        attempt: u32,
    ) -> Result<(), WorkerServiceError> {
        let failure = wire::decode_diagnostic(persisted.diagnostic().clone())?;
        let disposition = disposition(
            failure.code(),
            attempt,
            delivery.admitted.step().max_retries(),
        );
        let next = match disposition {
            FailureDisposition::Retry => attempt
                .checked_add(1)
                .and_then(|next| i32::try_from(next).ok()),
            FailureDisposition::Terminal => None,
        };
        if persisted.next_attempt() != next ||
            attempt < delivery.command().attempt()
        {
            return Err(WorkerServiceError::InvalidRetry);
        }

        self.publish_failure(
            delivery,
            attempt,
            disposition,
            failure.diagnostic(),
        )
        .await
    }

    async fn publish_failure(
        &self,
        delivery: &Delivery<'_>,
        attempt: u32,
        disposition: FailureDisposition,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<(), WorkerServiceError> {
        let result_id = match disposition {
            FailureDisposition::Terminal => {
                let result = ResultEvent::failed(
                    delivery.command(),
                    attempt,
                    diagnostic.wire_value(),
                );
                let result_id = result.event_id();
                self.release(
                    delivery,
                    result.into_publication(
                        delivery.command(),
                        WorkerDestination::DeadLetter,
                    ),
                )
                .await?;
                Some(result_id)
            },
            FailureDisposition::Retry => {
                sleep(delivery.admitted.step().retry_delay()).await;
                let retry = delivery
                    .admitted
                    .retry_after(attempt, Utc::now())
                    .ok_or(WorkerServiceError::InvalidRetry)?;
                if retry.lineage().is_some() {
                    let event = wire::command_publication(&retry)?;
                    self.release(delivery, event).await?;
                } else {
                    self.release_command(delivery, retry).await?;
                }
                None
            },
        };

        self.release(
            delivery,
            lineage_event(delivery.command(), "failed", attempt, result_id),
        )
        .await?;
        let occurrence = diagnostic.occurrence_id().to_string();
        let command = delivery.command().event_id().to_string();
        tracing::Span::current()
            .record("galadril.error.code", diagnostic.code().as_str());
        emit_vision_step_failed(
            diagnostic.code(),
            &occurrence,
            i64::from(attempt),
            diagnostic.phase(),
            None,
            &command,
        );
        emit_vision_step_failed(
            diagnostic.code(),
            &occurrence,
            i64::from(attempt),
            VisionPhase::Result,
            Some(matches!(disposition, FailureDisposition::Retry)),
            &command,
        );
        Ok(())
    }

    async fn publish_result(
        &self,
        delivery: &Delivery<'_>,
        result: ResultEvent,
        successors: Vec<PipelineCommand>,
    ) -> Result<(), WorkerServiceError> {
        let command = delivery.command();
        let result_id = result.event_id();
        let attempt = result.attempt();
        self.release(
            delivery,
            result.into_publication(command, WorkerDestination::Results),
        )
        .await?;
        self.release(
            delivery,
            lineage_event(command, "completed", attempt, Some(result_id)),
        )
        .await?;

        for successor in successors {
            self.release_command(delivery, successor).await?;
        }
        Ok(())
    }

    async fn release(
        &self,
        delivery: &Delivery<'_>,
        event: WorkerPublication,
    ) -> Result<(), WorkerServiceError> {
        self.gate
            .publish(&delivery.gol, None, |_| {
                self.publisher.publish(delivery.command().identity(), event)
            })
            .await?;
        Ok(())
    }

    async fn release_command(
        &self,
        delivery: &Delivery<'_>,
        mut recipient: PipelineCommand,
    ) -> Result<(), WorkerServiceError> {
        let publication = delivery.admitted.publication();
        let step = publication
            .step(recipient.step_id())
            .ok_or(WorkerServiceError::InvalidResult)?;
        let scope = transfer_scope(publication, step, &recipient)?;
        let handoff = GolHandoff::new(&scope, recipient.event_id());

        self.gate
            .publish(&delivery.gol, Some(handoff), |receipt| async {
                let receipt = receipt.ok_or(BrokerFailure::Rejected)?;
                recipient
                    .release(receipt.as_str().to_owned())
                    .map_err(|_| BrokerFailure::Rejected)?;
                let event = wire::command_publication(&recipient)
                    .map_err(|_| BrokerFailure::Rejected)?;
                self.publisher.publish(recipient.identity(), event).await
            })
            .await?;

        Ok(())
    }
}

struct Delivery<'a> {
    admitted: AdmittedCommand<'a>,
    gol: AdmittedGolCommand,
}

impl Delivery<'_> {
    fn command(&self) -> &PipelineCommand {
        self.admitted.command()
    }
}

fn transfer_scope(
    publication: &Publication,
    step: &StepRoute,
    command: &PipelineCommand,
) -> Result<GolTransferScope, GolError> {
    let identity = publication.identity();
    let transfer = step
        .parameters()
        .get("gol_transfer_symbol_key")
        .and_then(Value::as_str)
        .ok_or(GolError::Denied)?;
    let source = command.storage_path().ok_or(GolError::Denied)?;

    GolTransferScope::new(
        identity.tenant_id(),
        identity.pipeline_id(),
        identity.revision_id(),
        step.id(),
        source,
        transfer,
    )
}

fn causal_outcome(
    command: &PipelineCommand,
    receipt: Map<String, Value>,
) -> Result<ScientificOutcome, WorkerServiceError> {
    match validate_causal_receipt(&receipt)? {
        CausalStatus::Completed => {
            let record = command
                .payload()
                .get("record")
                .filter(|record| record.is_object())
                .ok_or(WorkerServiceError::InvalidResult)?;
            let output = Map::from_iter([
                ("record".to_owned(), record.clone()),
                ("data".to_owned(), Value::Object(receipt)),
            ]);
            Ok(ScientificOutcome::Completed { output })
        },
        CausalStatus::Failed => Ok(ScientificOutcome::CommittedCausalFailure),
    }
}

fn hipporag2_route(step: &StepRoute) -> bool {
    step.kind() == StepKind::Sink &&
        step.capability_id() == Some("core.output.hipporag2") &&
        step.capability_version()
            .is_none_or(|version| version == "1.0.0")
}

fn disposition(
    code: ErrorCode,
    attempt: u32,
    max_retries: u32,
) -> FailureDisposition {
    if matches!(code, ErrorCode::Unavailable | ErrorCode::DeadlineExceeded) &&
        attempt < max_retries
    {
        FailureDisposition::Retry
    } else {
        FailureDisposition::Terminal
    }
}

#[cfg(test)]
#[path = "worker_service_tests.rs"]
mod tests;

#[cfg(test)]
#[path = "worker_service_flow_tests.rs"]
mod flow_tests;
