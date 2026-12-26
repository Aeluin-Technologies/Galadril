//! Published worker outputs whose authority is limited to one domain
//! projection.

use galadril_registry::gol::projection::{
    ProjectionApproval, ProjectionContract,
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
                let parameters = route.parameters();
                if parameters.len() != 1 ||
                    parameters
                        .get("gol_transfer_symbol_key")
                        .and_then(Value::as_str)
                        .is_none_or(str::is_empty) ||
                    route.trigger() != crate::publication::Trigger::Manual ||
                    route.requires_resolver_input_attestation() ||
                    route.max_retries() != 0
                {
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
        let projection = PluginProjection::new(
            &policy.input_path,
            &policy.output_key,
            policy.projection_version,
            contract,
        )?;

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
        let data = self.projection.input(admitted.command().payload())?;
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

struct PluginProjection {
    input: Box<[Box<str>]>,
    output_key: Box<str>,
    contract: Option<Box<ProjectionContract>>,
}

impl PluginProjection {
    fn new(
        input: &str,
        output: &str,
        version: u8,
        contract: Option<Box<ProjectionContract>>,
    ) -> Result<Self, WorkerServiceError> {
        let input =
            input.split('.').map(Box::<str>::from).collect::<Box<[_]>>();
        let allowed_prefix = match input.as_ref() {
            [first, ..] if first.as_ref() == "data" => true,
            [first, second, _, ..] => {
                first.as_ref() == "record" && second.as_ref() == "raw_payload"
            },
            _ => false,
        };
        if !matches!((version, &contract), (1, None) | (2, Some(_))) ||
            !allowed_prefix ||
            input.len() > 8 ||
            !input.iter().all(|segment| valid_field(segment)) ||
            !valid_field(output)
        {
            return Err(WorkerServiceError::UnsupportedStep);
        }
        Ok(Self {
            input,
            output_key: output.into(),
            contract,
        })
    }

    fn input(
        &self,
        original: &Map<String, Value>,
    ) -> Result<Value, WorkerServiceError> {
        value_at(original, &self.input)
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

fn valid_field(name: &str) -> bool {
    name.len() <= 64 &&
        name.bytes()
            .next()
            .is_some_and(|byte| byte.is_ascii_alphabetic()) &&
        name.bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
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
