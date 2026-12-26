//! Validates the execution policy of an operator-pinned worker binding.

use galadril_telemetry::contract::{ErrorCode, VisionPhase};
use serde_json::{Map, Value};
use uuid::Uuid;
use vision_orchestration::model::{
    Affinity, BindingId, ModelId, ProfileId, Requirements, RuntimeName,
};

use super::extensions::PluginCapability;
use super::regex::RegexAuthority;
use super::slm::SlmAuthority;
use super::wire::{ScientificOutcome, decode_worker_outcome};
use super::{WorkerServiceError, hipporag2_route};
use crate::admission::AdmittedCommand;
use crate::execution_output::ExecutionOutput;
use crate::publication::{
    Publication, PublicationId, RoutingStrategy, StepKind,
};

/// A worker profile pinned by the operator to one scientific step.
pub struct ScientificBinding {
    publication: PublicationId,
    pub(super) step: RuntimeName,
    profile: RuntimeName,
    pub(super) requirements: Requirements,
    pub(super) kind: ScientificStep,
}

pub(super) enum ScientificStep {
    Inference,
    ReadOnlyResolution,
    TransactionalSink,
    Journaled(JournaledStep),
    PluginAlgorithm(PluginCapability),
    RegexRoute(RegexAuthority),
    SlmRoute(SlmAuthority),
}

#[derive(Clone, Copy)]
pub(super) enum JournaledStep {
    Causal,
    Identity,
    HippoRag2,
}

impl JournaledStep {
    pub(super) const fn unconfirmed(self) -> WorkerServiceError {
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
        Self::plugin_algorithm_with_projection(
            publication,
            step,
            profile,
            requirements,
            approved_artifact_sha256,
            None,
        )
    }

    /// Bind one operator-selected algorithm and its private GOL profile.
    /// The publication supplies only a commitment. The isolated runtime
    /// must still verify the artifact and the permit for that publication.
    ///
    /// # Errors
    ///
    /// Rejects inconsistent bindings, missing profiles, mismatched pins and
    /// attempts to attach a typed approval to an untyped publication.
    pub fn plugin_algorithm_with_projection(
        publication: &Publication,
        step: RuntimeName,
        profile: RuntimeName,
        requirements: Requirements,
        approved_artifact_sha256: &str,
        approval: Option<
            galadril_registry::gol::projection::ProjectionApproval,
        >,
    ) -> Result<Self, WorkerServiceError> {
        let route = publication
            .step(step.as_str())
            .filter(|route| route.kind() == StepKind::Algorithm)
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let approved_artifact_sha256 = crate::ArtifactDigest::try_from(
            approved_artifact_sha256.to_owned(),
        )
        .map_err(|_| WorkerServiceError::UnsupportedStep)?;
        let capability = PluginCapability::compile(
            publication,
            route,
            &approved_artifact_sha256,
            approval,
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

    pub(super) fn decode_result(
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
        match (&self.kind, decode_worker_outcome(Value::Object(reply))) {
            (
                ScientificStep::RegexRoute(authority),
                Ok(ScientificOutcome::Completed { output }),
            ) => authority
                .project(original, output.into_payload())
                .map(|output| ScientificOutcome::Completed {
                    output: ExecutionOutput::Routing(output),
                })
                .unwrap_or_else(|_| invalid()),
            (
                ScientificStep::PluginAlgorithm(capability),
                Ok(ScientificOutcome::Completed { output }),
            ) => capability
                .project(original, output.into_payload())
                .map(|output| ScientificOutcome::Completed {
                    output: ExecutionOutput::Dynamic(output),
                })
                .unwrap_or_else(|_| invalid()),
            (
                ScientificStep::SlmRoute(authority),
                Ok(ScientificOutcome::Completed { output }),
            ) => authority
                .project(admitted.step(), original, output.into_payload())
                .map(|output| ScientificOutcome::Completed {
                    output: ExecutionOutput::Routing(output),
                })
                .unwrap_or_else(|_| invalid()),
            (
                ScientificStep::Inference,
                Ok(ScientificOutcome::Completed { output }),
            ) => ScientificOutcome::Completed {
                output: ExecutionOutput::Inference(output.into_payload()),
            },
            (_, Ok(outcome)) => outcome,
            (_, Err(_)) => invalid(),
        }
    }

    pub(super) fn is_fenced(&self) -> bool {
        matches!(
            self.kind,
            ScientificStep::TransactionalSink | ScientificStep::Journaled(_)
        )
    }

    pub(super) fn affinity(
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
            (ScientificStep::Inference, StepKind::Inference) => step
                .inference_affinity()
                .ok_or(WorkerServiceError::UnsupportedStep)?,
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
            publication.tenant().clone(),
            BindingId::try_from(binding.to_string())?,
            ProfileId::try_from(self.profile.as_str())?,
            ModelId::try_from(model)?,
        ))
    }
}
