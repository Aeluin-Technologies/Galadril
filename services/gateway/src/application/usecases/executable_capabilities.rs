//! Live classification of exact pipeline capabilities by Registry.

use std::collections::{HashMap, HashSet};

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;
use uuid::Uuid;

/// The exact capability reference from a compiled pipeline graph.
#[derive(Clone, Copy, Eq, Hash, PartialEq)]
pub(crate) struct ExecutableCapability<'a> {
    pub(crate) id: &'a str,
    pub(crate) version: Option<&'a str>,
}

/// A tenant's active releases and explicitly permitted unmanaged versions.
pub(crate) type AvailableExecutableVersions =
    HashMap<String, HashSet<Option<String>>>;

/// Successful decisions from the live authority. Disabled, unknown, and
/// rejected releases never produce a classification.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum ExecutableClass {
    Unmanaged,
    Approved {
        binding: AlgorithmProposal,
        activation_revision: Uuid,
    },
}

/// The exact executable artifact and closed projection approved by Registry.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub(crate) struct AlgorithmProposal {
    pub(crate) artifact_sha256: String,
    pub(crate) projection_version: u32,
    pub(crate) input_path: String,
    pub(crate) output_key: String,
}

impl ExecutableClass {
    /// A managed effect needs the same immutable proposal binding as the live
    /// activation. Unmanaged work cannot carry a managed binding.
    pub(crate) fn verify_published_binding(
        &self,
        binding: Option<&Value>,
    ) -> Result<()> {
        match (self, binding) {
            (Self::Unmanaged, None) => Ok(()),
            (
                Self::Approved {
                    binding: approved, ..
                },
                Some(value),
            ) => {
                let binding: AlgorithmProposal =
                    AlgorithmProposal::deserialize(value)
                        .context("Published algorithm binding unavailable")?;
                ensure!(
                    &binding == approved,
                    "Published algorithm binding conflict"
                );
                Ok(())
            },
            _ => anyhow::bail!("Published algorithm binding unavailable"),
        }
    }
}

#[async_trait::async_trait]
pub(crate) trait ExecutableCapabilityAuthority: Send + Sync {
    /// Returns only versions with an affirmative live discovery decision.
    async fn available_versions(
        &self,
        _tenant: &str,
    ) -> Result<AvailableExecutableVersions> {
        anyhow::bail!("Executable capability discovery unavailable")
    }

    /// Classifies the exact reference under the authenticated tenant's current
    /// activation. Errors include inactive, revoked, and
    /// authority-unavailable.
    async fn classify(
        &self,
        tenant: &str,
        capability: ExecutableCapability<'_>,
    ) -> Result<ExecutableClass>;
}

/// Chooses which validated graph shape, if any, the legacy runtime must check.
#[derive(Debug, PartialEq)]
pub(crate) enum LegacyValidation {
    NotRequired,
    Original,
    Projected(Value),
}

/// Uses Registry as the sole authority for managed algorithms and preserves
/// the original graph for storage. Scribe receives only the unmanaged
/// capabilities plus the same structural graph.
pub(crate) async fn legacy_validation(
    authority: &dyn ExecutableCapabilityAuthority,
    tenant: &str,
    definition: &Value,
) -> Result<LegacyValidation> {
    let mut resolved = HashMap::new();
    let mut managed_steps = Vec::new();
    let mut has_legacy = false;
    for group in ["sources", "pipeline"] {
        let blocks = definition
            .get(group)
            .and_then(Value::as_array)
            .context("Compiled pipeline blocks unavailable")?;
        for (index, block) in blocks.iter().enumerate() {
            let Some(id) =
                block.get("capability_id").filter(|id| !id.is_null())
            else {
                continue;
            };
            let id = id
                .as_str()
                .filter(|id| !id.is_empty())
                .context("Invalid executable capability reference")?;
            let version = block
                .get("capability_version")
                .filter(|value| !value.is_null())
                .map(|value| {
                    value
                        .as_str()
                        .filter(|version| !version.is_empty())
                        .context("Invalid executable capability version")
                })
                .transpose()?;
            let reference = ExecutableCapability { id, version };
            let class = match resolved.entry(reference) {
                std::collections::hash_map::Entry::Occupied(entry) => {
                    entry.into_mut()
                },
                std::collections::hash_map::Entry::Vacant(entry) => {
                    entry.insert(authority.classify(tenant, reference).await?)
                },
            };
            if let Some(binding) = block
                .get("capability_binding")
                .filter(|value| !value.is_null())
            {
                class.verify_published_binding(Some(binding))?;
            }
            match class {
                ExecutableClass::Unmanaged => has_legacy = true,
                ExecutableClass::Approved { .. } => {
                    ensure!(
                        group == "pipeline" &&
                            version.is_some() &&
                            block.get("type").and_then(Value::as_str) ==
                                Some("algorithm"),
                        "Incompatible executable capability binding"
                    );
                    managed_steps.push(index);
                },
            }
        }
    }

    if !has_legacy {
        return Ok(LegacyValidation::NotRequired);
    }
    if managed_steps.is_empty() {
        return Ok(LegacyValidation::Original);
    }
    let mut projection = definition.clone();
    let blocks = projection
        .get_mut("pipeline")
        .and_then(Value::as_array_mut)
        .context("Compiled pipeline blocks unavailable")?;
    for index in managed_steps {
        let block = blocks
            .get_mut(index)
            .and_then(Value::as_object_mut)
            .context("Compiled pipeline block unavailable")?;
        block.retain(|key, _| matches!(key.as_str(), "step" | "input_from"));
        block.insert("type".to_owned(), Value::String("forward".to_owned()));
    }
    Ok(LegacyValidation::Projected(projection))
}

#[cfg(test)]
mod tests {
    use anyhow::{bail, ensure};
    use serde_json::json;

    use super::*;

    struct CurrentAuthority;

    #[async_trait::async_trait]
    impl ExecutableCapabilityAuthority for CurrentAuthority {
        async fn classify(
            &self,
            tenant: &str,
            capability: ExecutableCapability<'_>,
        ) -> Result<ExecutableClass> {
            ensure!(tenant == "tenant_a", "Capability unavailable");
            match (capability.id, capability.version) {
                ("fixture.algorithm.legacy", _) => {
                    Ok(ExecutableClass::Unmanaged)
                },
                ("fixture.algorithm.approved", Some("1.0.0")) => {
                    Ok(ExecutableClass::Approved {
                        activation_revision: Uuid::from_u128(
                            0x11111111_1111_4111_8111_111111111111,
                        ),
                        binding: AlgorithmProposal {
                            artifact_sha256: "a".repeat(64),
                            projection_version: 1,
                            input_path: "data".into(),
                            output_key: "count".into(),
                        },
                    })
                },
                _ => bail!("Capability unavailable"),
            }
        }
    }

    fn graph(algorithm: Value) -> Value {
        json!({
            "name": "fixture", "sources": [{"id": "source"}],
            "pipeline": [algorithm, {
                "step": "legacy", "type": "algorithm", "input_from": ["managed"],
                "capability_id": "fixture.algorithm.legacy",
            }]
        })
    }

    fn managed(version: &str) -> Value {
        json!({
            "step": "managed", "type": "algorithm", "input_from": ["source"],
            "capability_id": "fixture.algorithm.approved", "capability_version": version,
            "params": {"operation": "count"}
        })
    }

    #[tokio::test]
    async fn authorized_algorithm_preserves_graph_for_legacy_validation()
    -> Result<()> {
        let original = graph(managed("1.0.0"));
        let LegacyValidation::Projected(validation) =
            legacy_validation(&CurrentAuthority, "tenant_a", &original)
                .await?
        else {
            bail!("expected a legacy validation projection");
        };
        assert_eq!(
            validation.pointer("/pipeline/0"),
            Some(
                &json!({"step": "managed", "type": "forward", "input_from": ["source"]})
            )
        );
        assert_eq!(
            validation.pointer("/pipeline/1"),
            original.pointer("/pipeline/1")
        );
        assert_eq!(
            original.pointer("/pipeline/0/capability_version"),
            Some(&json!("1.0.0"))
        );
        Ok(())
    }

    #[tokio::test]
    async fn unknown_versions_and_other_tenants_never_reach_legacy_validation()
    {
        for (tenant, version) in
            [("tenant_a", "2.0.0"), ("other_tenant", "1.0.0")]
        {
            assert!(
                legacy_validation(
                    &CurrentAuthority,
                    tenant,
                    &graph(managed(version))
                )
                .await
                .is_err()
            );
        }
    }
}
