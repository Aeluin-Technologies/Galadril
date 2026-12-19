//! A profile is a closed graph. No reference can select another owner.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};

use super::contract::{
    Capability, ModelBinding, ModelDefinition, ModelDeployment, PRIVATE_SLOT,
    ProviderConnection, Target, name,
};
use crate::domain::embedding::{EmbeddingCatalog, EmbeddingProfile};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Configuration {
    version: u8,
    definitions: Vec<ModelDefinition>,
    deployments: Vec<ModelDeployment>,
    connections: Vec<ProviderConnection>,
    bindings: Vec<ModelBinding>,
}

/// Complete configuration owned by a tenant or the platform at one revision.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(try_from = "Configuration")]
pub struct ModelProfile(Configuration);

/// Validated references for local admission, without provider credentials.
pub struct LocalDeployment<'a> {
    /// Definition whose declared operations must fit the selected runtime.
    pub definition: &'a ModelDefinition,
    /// Name of the operator-approved runtime.
    pub runtime: &'a str,
    /// Requested GPU units.
    pub gpus: u16,
    /// Immutable snapshot identity and licensing.
    pub artifact: &'a super::ModelArtifact,
}

fn unique<'a>(ids: impl Iterator<Item = &'a str>) -> Result<()> {
    let mut seen = BTreeSet::new();
    for id in ids {
        ensure!(
            name(id) && seen.insert(id) && seen.len() <= 256,
            "Invalid or duplicate model resource"
        );
    }
    Ok(())
}

impl TryFrom<Configuration> for ModelProfile {
    type Error = anyhow::Error;

    fn try_from(config: Configuration) -> Result<Self> {
        ensure!(
            config.version == 1 &&
                config.bindings.len() <= 512 &&
                serde_json::to_vec(&config)?.len() <= 1024 * 1024,
            "Invalid model profile"
        );
        unique(config.connections.iter().map(|item| item.id.as_str()))?;
        unique(config.definitions.iter().map(|item| item.id.as_str()))?;
        unique(config.deployments.iter().map(|item| item.id.as_str()))?;
        for connection in &config.connections {
            connection.validate()?;
        }
        for definition in &config.definitions {
            definition.validate()?;
        }
        let profile = Self(config);
        for deployment in &profile.0.deployments {
            let definition = profile.definition(deployment)?;
            ensure!(name(&deployment.revision), "Invalid deployment revision");
            match &deployment.target {
                Target::Private { runtime, artifact } => {
                    definition.validate_private(runtime)?;
                    artifact.validate()?;
                },
                Target::Remote { connection } => {
                    definition.validate_external()?;
                    profile.connection(connection)?;
                },
                Target::Ray {
                    artifact,
                    runtime,
                    cpus,
                    gpus,
                } => {
                    definition.validate_external()?;
                    definition.validate_local_name()?;
                    ensure!(
                        runtime != "gliner" &&
                            name(runtime) &&
                            (1..=256).contains(cpus) &&
                            *gpus <= 64,
                        "Invalid model resources"
                    );
                    artifact.validate()?;
                },
            }
        }
        let mut keys = BTreeSet::new();
        for binding in &profile.0.bindings {
            let deployment = profile.deployment(binding)?;
            let definition = profile.definition(deployment)?;
            ensure!(
                matches!(deployment.target, Target::Private { .. }) ==
                    (binding.slot.as_deref() == Some(PRIVATE_SLOT)),
                "Reserved privacy binding"
            );
            ensure!(
                binding.slot.as_deref().is_none_or(name) &&
                    keys.insert((binding.capability, &binding.slot)) &&
                    definition.capabilities.contains(&binding.capability),
                "Invalid or duplicate model binding"
            );
        }
        for binding in &profile.0.bindings {
            profile.check_embedding(binding)?;
        }
        ensure!(
            profile.artifacts().count() <= 16,
            "Model artifact quota exceeded"
        );
        EmbeddingCatalog::validate_selection(&profile.spaces(false)?)?;
        Ok(profile)
    }
}

impl ModelProfile {
    /// Whether this write must use the dedicated snapshot import budget.
    pub fn has_local_deployments(&self) -> bool {
        self.artifacts().next().is_some()
    }

    pub(crate) fn artifacts(
        &self,
    ) -> impl Iterator<Item = Result<LocalDeployment<'_>>> {
        self.0.deployments.iter().filter_map(|deployment| {
            match &deployment.target {
                Target::Ray {
                    runtime,
                    artifact,
                    gpus,
                    ..
                } => Some(self.definition(deployment).map(|definition| {
                    LocalDeployment {
                        runtime,
                        artifact,
                        gpus: *gpus,
                        definition,
                    }
                })),
                Target::Private { runtime, artifact } => {
                    Some(self.definition(deployment).map(|definition| {
                        LocalDeployment {
                            runtime,
                            artifact,
                            gpus: 0,
                            definition,
                        }
                    }))
                },
                Target::Remote { .. } => None,
            }
        })
    }

    pub(crate) fn spaces(
        &self,
        active_only: bool,
    ) -> Result<Vec<EmbeddingProfile>> {
        let mut spaces = Vec::new();
        for binding in &self.0.bindings {
            if let Some(pair) = &binding.embedding_profile {
                let query = binding
                    .query_deployment
                    .as_deref()
                    .context("Missing query deployment")?;
                if active_only {
                    ensure!(
                        self.deployment(binding)?.available &&
                            self.by_id(query)?.available,
                        "Embedding deployment unavailable"
                    );
                }
                if !spaces.contains(pair) {
                    spaces.push(pair.clone());
                }
            }
        }
        Ok(spaces)
    }

    pub(crate) fn has_embedding_default(&self) -> bool {
        self.0.bindings.iter().any(|binding| {
            binding.capability == Capability::Embedding &&
                binding.slot.is_none()
        })
    }

    pub(crate) fn valid_platform_bindings(&self) -> bool {
        self.0.bindings.iter().all(|binding| {
            binding
                .slot
                .as_deref()
                .is_none_or(|slot| slot == PRIVATE_SLOT)
        })
    }

    pub(crate) fn valid_tenant_deployments(&self) -> bool {
        self.0.deployments.iter().all(|deployment| {
            !matches!(deployment.target, Target::Private { .. })
        })
    }

    pub(super) fn select(
        &self,
        capability: Capability,
        slot: &str,
    ) -> Option<&ModelBinding> {
        let find = |key| {
            self.0.bindings.iter().find(|binding| {
                binding.capability == capability &&
                    binding.slot.as_deref() == key
            })
        };
        if slot == PRIVATE_SLOT {
            return find(Some(slot));
        }
        find(Some(slot)).or_else(|| find(None))
    }

    /// Look up the connection strictly within its owning profile.
    ///
    /// # Errors
    /// Fails for a missing connection.
    pub fn connection(&self, id: &str) -> Result<&ProviderConnection> {
        self.0
            .connections
            .iter()
            .find(|item| item.id == id)
            .context("Unknown provider connection")
    }

    pub(super) fn deployment(
        &self,
        binding: &ModelBinding,
    ) -> Result<&ModelDeployment> {
        self.by_id(&binding.deployment)
    }

    pub(super) fn by_id(&self, id: &str) -> Result<&ModelDeployment> {
        self.0
            .deployments
            .iter()
            .find(|item| item.id == id)
            .context("Unknown model deployment")
    }

    pub(super) fn definition(
        &self,
        deployment: &ModelDeployment,
    ) -> Result<&ModelDefinition> {
        self.0
            .definitions
            .iter()
            .find(|item| item.id == deployment.definition)
            .context("Unknown model definition")
    }
}
