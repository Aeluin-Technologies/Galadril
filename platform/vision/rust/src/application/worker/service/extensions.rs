//! Published worker outputs whose authority is limited to one domain
//! projection.

use galadril_registry::gol::projection::{
    ProjectionApproval, ProjectionContract, valid_algorithm_projection,
};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use super::WorkerServiceError;
use super::native::value_at;
use crate::admission::AdmittedCommand;
use crate::publication::{Publication, StepKind, StepRoute};

const RESULT_NAMESPACE: &str = "algorithm_results";

pub(super) struct PluginCapability {
    id: Box<str>,
    version: Box<str>,
    publication_sha256: crate::domain::artifact::PublicationDigest,
    artifact_sha256: crate::ArtifactDigest,
    projection: PluginProjection,
}

impl PluginCapability {
    pub(super) fn typed(&self) -> bool {
        self.projection.contract.is_some()
    }

    pub(super) fn artifact_sha256(&self) -> &crate::ArtifactDigest {
        &self.artifact_sha256
    }

    pub(super) fn compile(
        publication: &Publication,
        route: &StepRoute,
        approved_artifact_sha256: &crate::ArtifactDigest,
        approval: Option<ProjectionApproval>,
    ) -> Result<Self, WorkerServiceError> {
        if route.kind() != StepKind::Algorithm ||
            route.model().is_some() ||
            route.artifact_path().is_some()
        {
            return Err(WorkerServiceError::UnsupportedStep);
        }
        let policy = route
            .capability_binding()
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        if &policy.artifact_sha256 != approved_artifact_sha256 {
            return Err(WorkerServiceError::UnsupportedStep);
        }

        let id = route
            .capability_id()
            .filter(|id| valid_capability_id(id))
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let version = route
            .capability_version()
            .filter(|version| valid_capability_version(version))
            .ok_or(WorkerServiceError::UnsupportedStep)?;
        let contract = match (&policy.gol_projection_sha256, approval) {
            (None, None) => None,
            (Some(expected), Some(approval)) => {
                if transfer_anchor(route).is_none() {
                    return Err(WorkerServiceError::UnsupportedStep);
                }
                let profile = approval
                    .compile()
                    .filter(|contract| contract.pin() == expected.as_str())
                    .ok_or(WorkerServiceError::UnsupportedStep)?;
                Some(Box::new(profile))
            },
            _ => return Err(WorkerServiceError::UnsupportedStep),
        };
        let projection = match contract {
            Some(profile) if profile.parent_output().is_some() => {
                PluginProjection::from_parent(publication, route, profile)?
            },
            other => PluginProjection::new(
                &policy.input_path,
                &policy.output_key,
                policy.projection_version,
                other,
            )?,
        };

        Ok(Self {
            id: id.into(),
            version: version.into(),
            publication_sha256: publication.definition_digest().clone(),
            artifact_sha256: approved_artifact_sha256.clone(),
            projection,
        })
    }

    pub(super) fn matches(
        &self,
        publication: &Publication,
        step: &StepRoute,
    ) -> bool {
        step.kind() == StepKind::Algorithm &&
            step.capability_id() == Some(self.id.as_ref()) &&
            step.capability_version() == Some(self.version.as_ref()) &&
            publication.definition_digest() == &self.publication_sha256
    }

    pub(super) fn envelope(
        &self,
        admitted: &AdmittedCommand<'_>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        let payload = admitted.command().payload();
        if self.typed() &&
            admitted
                .step()
                .single_parent(admitted.publication())
                .is_none() &&
            payload.contains_key(RESULT_NAMESPACE)
        {
            return Err(WorkerServiceError::InvalidResult);
        }
        let data = self.projection.input(payload)?;
        let parameters = admitted
            .step()
            .parameters()
            .iter()
            .filter(|(name, _)| !name.starts_with("gol_"))
            .map(|(name, value)| (name.clone(), value.clone()))
            .collect::<Map<_, _>>();

        Ok(Map::from_iter([
            (
                "plugin_binding".to_owned(),
                json!({
                    "capability_id": self.id.as_ref(),
                    "capability_version": self.version.as_ref(),
                    "publication_sha256": self.publication_sha256,
                    "artifact_sha256": self.artifact_sha256,
                }),
            ),
            ("data".to_owned(), data),
            ("parameters".to_owned(), Value::Object(parameters)),
        ]))
    }

    pub(super) fn project(
        &self,
        original: &Map<String, Value>,
        proposal: Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        self.projection.project(original, proposal)
    }
}

fn valid_capability_id(id: &str) -> bool {
    id.len() <= 128 &&
        id.contains('.') &&
        id.split('.').all(|segment| {
            let mut bytes = segment.bytes();
            bytes.next().is_some_and(|byte| byte.is_ascii_lowercase()) &&
                bytes.all(|byte| {
                    byte.is_ascii_lowercase() ||
                        byte.is_ascii_digit() ||
                        b"_-".contains(&byte)
                })
        })
}

fn valid_capability_version(version: &str) -> bool {
    (1..=64).contains(&version.len()) &&
        version.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || b"._+-".contains(&byte)
        })
}

fn transfer_anchor(route: &StepRoute) -> Option<&str> {
    let parameters = route.parameters();
    if parameters.len() != 1 ||
        route.trigger() != crate::publication::Trigger::Manual ||
        route.requires_resolver_input_attestation() ||
        route.max_retries() != 0
    {
        return None;
    }
    parameters
        .get("gol_transfer_symbol_key")?
        .as_str()
        .filter(|key| !key.is_empty())
}

enum ProjectionInput {
    External(Box<[Box<str>]>),
    Parent(Box<str>),
}

struct PluginProjection {
    input: ProjectionInput,
    output_key: Box<str>,
    contract: Option<Box<ProjectionContract>>,
}

impl PluginProjection {
    // Only the signed deployment and its immediate published producer may
    // select a result. The generic external path parser stays closed.
    fn from_parent(
        publication: &Publication,
        route: &StepRoute,
        contract: Box<ProjectionContract>,
    ) -> Result<Self, WorkerServiceError> {
        let invalid = || WorkerServiceError::UnsupportedStep;
        let key = contract.parent_output().ok_or_else(invalid)?;
        let policy = route.capability_binding().ok_or_else(invalid)?;
        let parent = route.single_parent(publication).ok_or_else(invalid)?;
        let producer = parent.capability_binding().ok_or_else(invalid)?;
        if policy.projection_version != 2 ||
            producer.projection_version != 2 ||
            producer.gol_projection_sha256.is_none() ||
            parent.kind() != StepKind::Algorithm ||
            parent.id() == route.id() ||
            publication.source(parent.id()).is_some() ||
            transfer_anchor(parent) != transfer_anchor(route) ||
            producer.output_key != key ||
            policy.input_path.strip_prefix("algorithm_results.") !=
                Some(key) ||
            !valid_algorithm_projection(
                2,
                &policy.input_path,
                &policy.output_key,
            )
        {
            return Err(invalid());
        }
        Ok(Self {
            input: ProjectionInput::Parent(key.into()),
            output_key: policy.output_key.as_str().into(),
            contract: Some(contract),
        })
    }

    fn new(
        input: &str,
        output: &str,
        version: u8,
        contract: Option<Box<ProjectionContract>>,
    ) -> Result<Self, WorkerServiceError> {
        // A typed external source has the same grammar as a legacy input.
        // Result reads must pass through from_parent.
        if !matches!((version, &contract), (1, None) | (2, Some(_))) ||
            !valid_algorithm_projection(1, input, output)
        {
            return Err(WorkerServiceError::UnsupportedStep);
        }
        let input =
            input.split('.').map(Box::<str>::from).collect::<Box<[_]>>();
        Ok(Self {
            input: ProjectionInput::External(input),
            output_key: output.into(),
            contract,
        })
    }

    fn input(
        &self,
        original: &Map<String, Value>,
    ) -> Result<Value, WorkerServiceError> {
        // WorkerService verifies the entire parent output against its
        // tenant-scoped checkpoint before either lookup or execution.
        let projected = match &self.input {
            ProjectionInput::External(path) => value_at(original, path),
            ProjectionInput::Parent(key) => original
                .get(RESULT_NAMESPACE)
                .and_then(Value::as_object)
                .and_then(|results| results.get(key.as_ref())),
        };
        projected
            .filter(|value| {
                self.contract
                    .as_ref()
                    .is_none_or(|profile| profile.accepts_input(value))
            })
            .cloned()
            .ok_or(WorkerServiceError::InvalidResult)
    }

    fn project(
        &self,
        original: &Map<String, Value>,
        mut proposal: Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        if proposal.len() != 1 {
            return Err(WorkerServiceError::InvalidResult);
        }
        let value = proposal
            .remove("proposal")
            .filter(|value| {
                self.contract
                    .as_ref()
                    .is_none_or(|profile| profile.accepts_output(value))
            })
            .ok_or(WorkerServiceError::InvalidResult)?;
        let mut output = original.clone();
        let results = output
            .entry(RESULT_NAMESPACE)
            .or_insert_with(|| Value::Object(Map::new()))
            .as_object_mut()
            .ok_or(WorkerServiceError::InvalidResult)?;
        if results.contains_key(self.output_key.as_ref()) {
            return Err(WorkerServiceError::InvalidResult);
        }
        results.insert(self.output_key.to_string(), value);

        Ok(output)
    }
}

pub(super) enum CausalStatus {
    Completed,
    Failed,
}

#[derive(Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
enum CausalReceipt<'a> {
    Success {
        cache_key: &'a str,
    },
    Skipped {
        cache_key: &'a str,
        reason: SkipReason,
    },
    Failed {
        cache_key: &'a str,
    },
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum SkipReason {
    CacheHit,
    EmptySlice,
    InsufficientTemporalSupport,
    UnsupportedTarget,
}

pub(super) fn validate_causal_receipt(
    receipt: &Map<String, Value>,
) -> Result<CausalStatus, WorkerServiceError> {
    // The effect journal owns the exact receipt. Decode the closed schema
    // while preserving its original values for the signed result.
    let wire = Value::Object(receipt.clone());
    let receipt = CausalReceipt::deserialize(&wire)
        .map_err(|_| WorkerServiceError::InvalidResult)?;
    let (cache_key, status) = match receipt {
        CausalReceipt::Success { cache_key } => {
            (cache_key, CausalStatus::Completed)
        },
        CausalReceipt::Skipped { cache_key, reason } => match reason {
            SkipReason::CacheHit |
            SkipReason::EmptySlice |
            SkipReason::InsufficientTemporalSupport |
            SkipReason::UnsupportedTarget => {
                (cache_key, CausalStatus::Completed)
            },
        },
        CausalReceipt::Failed { cache_key } => {
            (cache_key, CausalStatus::Failed)
        },
    };
    if !crate::domain::artifact::is_canonical_sha256(cache_key) {
        return Err(WorkerServiceError::InvalidResult);
    }
    Ok(status)
}

pub(super) fn hipporag2_projection(
    original: &Map<String, Value>,
    receipt: &Map<String, Value>,
) -> Result<Map<String, Value>, WorkerServiceError> {
    // At most 262,144 Unicode scalars are partitioned into 2,048-scalar
    // passages.
    let count = receipt
        .get("indexed_units")
        .and_then(Value::as_u64)
        .filter(|count| (1..=128).contains(count))
        .ok_or(WorkerServiceError::InvalidResult)?;
    if receipt.len() != 1 {
        return Err(WorkerServiceError::InvalidResult);
    }

    let mut output = original.clone();
    output.insert("indexed_units".to_owned(), Value::from(count));
    Ok(output)
}

#[cfg(test)]
#[path = "../../../../tests/unit/worker/extensions.rs"]
mod tests;
