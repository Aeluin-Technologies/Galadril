//! Only trusted Gateway clients receive plans. Audit and callers use the
//! execution receipt alone. Runtime code must reauthorize every use.

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::contract::{
    ModelBinding, ModelDeployment, PRIVATE_SLOT, Target, name,
};
use super::{
    Capability, ModelArtifact, ModelDefinition, ModelExecution, ModelProfile,
    Origin, ProviderConnection,
};
use crate::domain::embedding::{
    EmbeddingProfile, EncoderProfile, canonical_sha256,
};
use crate::domain::identity::{valid_revision, valid_tenant};

/// Fully resolved deployment restricted to one owner.
#[derive(Clone, Deserialize, Serialize, Eq, PartialEq)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum ExecutionTarget {
    /// An isolated operator-owned detector that must never dispatch to Ray.
    Private {
        /// Approved detector runtime.
        runtime: String,
        /// Immutable assets referenced by digest.
        artifact: ModelArtifact,
    },
    /// An authenticated external connection.
    Remote {
        /// Scoped metadata, including the opaque Vault reference.
        connection: ProviderConnection,
    },
    /// A fixed runtime running in the existing Ray cluster.
    Ray {
        /// Host-approved adapter name.
        runtime: String,
        /// Immutable assets referenced by digest.
        artifact: ModelArtifact,
        /// Requested CPU units.
        cpus: u16,
        /// Requested GPU units.
        gpus: u16,
    },
}

/// Query encoder route, always selected with the indexing encoder.
#[derive(Clone, Deserialize, Serialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ModelRoute {
    /// Credential-free receipt.
    pub execution: ModelExecution,
    /// Input and output contract.
    pub definition: ModelDefinition,
    /// Restricted routing data.
    pub target: ExecutionTarget,
}

/// One resolution at one revision. Embeddings include both encoder routes.
#[derive(Clone, Deserialize, Serialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ModelPlan {
    /// Credential-free receipt for the primary operation.
    pub execution: ModelExecution,
    /// Input and output contract.
    pub definition: ModelDefinition,
    /// Restricted routing data.
    pub target: ExecutionTarget,
    /// Explicit qualification of index and query roles.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub embedding_profile: Option<EmbeddingProfile>,
    /// Independently deployed query encoder.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub query: Option<ModelRoute>,
}

impl ExecutionTarget {
    fn adapter(&self) -> (&str, &str, bool) {
        match self {
            Self::Remote { connection } => {
                (&connection.provider, &connection.protocol, true)
            },
            Self::Ray { runtime, .. } => ("ray", runtime, false),
            Self::Private { runtime, .. } => ("private", runtime, false),
        }
    }

    fn check_encoder(
        &self,
        encoder: &EncoderProfile,
        definition: &ModelDefinition,
        revision: &str,
    ) -> Result<()> {
        ensure!(
            encoder.model() == definition.model &&
                encoder.revision() == revision &&
                definition.capabilities.contains(&Capability::Embedding) &&
                encoder
                    .modalities()
                    .iter()
                    .all(|m| definition.modalities.contains(m)),
            "Incompatible embedding deployment"
        );
        match self {
            Self::Private { .. } => {
                anyhow::bail!("Private detector cannot embed")
            },
            Self::Ray { artifact, .. } => ensure!(
                encoder.artifact_sha256() == Some(&artifact.weights),
                "Embedding artifact mismatch"
            ),
            Self::Remote { connection } => {
                let identity = canonical_sha256(&json!({
                    "provider": connection.provider, "protocol": connection.protocol,
                    "endpoint": connection.endpoint,"model": definition.model,"revision":revision
                }))?;
                ensure!(
                    encoder.remote_identity_sha256() == Some(&identity),
                    "Remote embedding identity mismatch"
                );
            },
        }
        Ok(())
    }
}

struct Admission<'a> {
    tenant: &'a str,
    slot: &'a str,
    revision: &'a str,
    execution_id: &'a str,
    origin: Origin,
}

impl ModelProfile {
    fn target(&self, deployment: &ModelDeployment) -> Result<ExecutionTarget> {
        Ok(match &deployment.target {
            Target::Private { runtime, artifact } => {
                ExecutionTarget::Private {
                    runtime: runtime.clone(),
                    artifact: artifact.clone(),
                }
            },
            Target::Remote { connection } => ExecutionTarget::Remote {
                connection: self.connection(connection)?.clone(),
            },
            Target::Ray {
                runtime,
                artifact,
                cpus,
                gpus,
            } => ExecutionTarget::Ray {
                runtime: runtime.clone(),
                artifact: artifact.clone(),
                cpus: *cpus,
                gpus: *gpus,
            },
        })
    }

    pub(super) fn check_embedding(
        &self,
        binding: &ModelBinding,
    ) -> Result<()> {
        match (
            binding.capability,
            &binding.embedding_profile,
            &binding.query_deployment,
        ) {
            (Capability::Embedding, Some(pair), Some(query)) => {
                for (deployment, encoder) in [
                    (self.deployment(binding)?, pair.index()),
                    (self.by_id(query)?, pair.query()),
                ] {
                    self.target(deployment)?.check_encoder(
                        encoder,
                        self.definition(deployment)?,
                        &deployment.revision,
                    )?;
                }
            },
            (Capability::Embedding, _, _) => {
                anyhow::bail!("Embedding pair required")
            },
            (_, None, None) => {},
            _ => anyhow::bail!("Unexpected embedding pair"),
        }
        Ok(())
    }

    fn route(
        &self,
        deployment: &ModelDeployment,
        binding: &ModelBinding,
        admission: &Admission<'_>,
    ) -> Result<ModelRoute> {
        ensure!(deployment.available, "Model deployment unavailable");
        let definition = self.definition(deployment)?;
        let target = self.target(deployment)?;
        let (provider, adapter, remote) = target.adapter();
        // A connection ID can survive a provider migration. Bind remote
        // semantics to the destination while allowing credential rotation.
        let contract = match &target {
            ExecutionTarget::Remote { connection } => serde_json::to_value((
                definition,
                deployment,
                binding,
                &connection.provider,
                &connection.protocol,
                &connection.endpoint,
            ))?,
            ExecutionTarget::Ray { .. } | ExecutionTarget::Private { .. } => {
                serde_json::to_value((definition, deployment, binding))?
            },
        };
        let execution = ModelExecution {
            tenant: admission.tenant.to_owned(),
            slot: admission.slot.to_owned(),
            capability: binding.capability,
            origin: admission.origin,
            profile_revision: admission.revision.to_owned(),
            execution_id: admission.execution_id.to_owned(),
            deployment: deployment.id.clone(),
            model: definition.model.clone(),
            revision: deployment.revision.clone(),
            provider: provider.to_owned(),
            adapter: adapter.to_owned(),
            contract_sha256: canonical_sha256(&contract)?,
            remote_weights_unverified: remote,
        };
        Ok(ModelRoute {
            execution,
            definition: definition.clone(),
            target,
        })
    }

    pub(crate) fn resolve(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
        platform: bool,
        revision: &str,
        execution_id: &str,
    ) -> Result<Option<ModelPlan>> {
        ensure!(name(slot), "Invalid model slot");
        ensure!(
            platform || self.valid_tenant_deployments(),
            "Invalid tenant model profile"
        );
        let Some(binding) = self.select(capability, slot) else {
            return Ok(None);
        };
        let origin = if platform {
            ensure!(
                self.valid_platform_bindings(),
                "Invalid platform model profile"
            );
            Origin::Platform
        } else if binding.slot.is_some() {
            Origin::TenantBinding
        } else {
            Origin::TenantDefault
        };
        let admission = Admission {
            tenant,
            slot,
            revision,
            execution_id,
            origin,
        };
        let primary =
            self.route(self.deployment(binding)?, binding, &admission)?;
        let query = binding
            .query_deployment
            .as_deref()
            .map(|id| self.route(self.by_id(id)?, binding, &admission))
            .transpose()?;
        Ok(Some(ModelPlan {
            execution: primary.execution,
            definition: primary.definition,
            target: primary.target,
            embedding_profile: binding.embedding_profile.clone(),
            query,
        }))
    }
}

impl ModelPlan {
    pub(crate) fn verify(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<()> {
        ensure!(
            valid_tenant(tenant) &&
                name(slot) &&
                self.execution.tenant == tenant &&
                self.execution.slot == slot &&
                self.execution.capability == capability &&
                valid_revision(&self.execution.profile_revision) &&
                uuid::Uuid::try_parse(&self.execution.execution_id)?
                    .to_string() ==
                    self.execution.execution_id,
            "Mismatched model plan"
        );
        let check = |execution: &ModelExecution,
                     definition: &ModelDefinition,
                     target: &ExecutionTarget|
         -> Result<()> {
            definition.validate()?;
            ensure!(
                execution.model == definition.model &&
                    definition.capabilities.contains(&capability) &&
                    name(&execution.deployment) &&
                    name(&execution.revision) &&
                    target.adapter() ==
                        (
                            execution.provider.as_str(),
                            execution.adapter.as_str(),
                            execution.remote_weights_unverified
                        ),
                "Mismatched execution target"
            );
            ensure!(
                matches!(target, ExecutionTarget::Private { .. }) ==
                    (slot == PRIVATE_SLOT),
                "Reserved privacy binding"
            );
            match target {
                ExecutionTarget::Private { runtime, artifact } => {
                    ensure!(
                        execution.origin == Origin::Platform,
                        "Private detector requires operator"
                    );
                    definition.validate_private(runtime)?;
                    artifact.validate()?;
                },
                ExecutionTarget::Remote { connection } => {
                    definition.validate_external()?;
                    connection.validate()?
                },
                ExecutionTarget::Ray {
                    runtime,
                    artifact,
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
                        "Invalid runtime"
                    );
                    artifact.validate()?;
                },
            }
            Ok(())
        };
        check(&self.execution, &self.definition, &self.target)?;
        if capability == Capability::Embedding {
            let pair = self
                .embedding_profile
                .as_ref()
                .context("Missing encoder pair")?;
            let query =
                self.query.as_ref().context("Missing query encoder")?;
            ensure!(
                query.execution.tenant == tenant &&
                    query.execution.origin == self.execution.origin &&
                    query.execution.slot == slot &&
                    query.execution.capability == capability &&
                    query.execution.execution_id ==
                        self.execution.execution_id &&
                    query.execution.profile_revision ==
                        self.execution.profile_revision,
                "Mismatched query route"
            );
            check(&query.execution, &query.definition, &query.target)?;
            self.target.check_encoder(
                pair.index(),
                &self.definition,
                &self.execution.revision,
            )?;
            query.target.check_encoder(
                pair.query(),
                &query.definition,
                &query.execution.revision,
            )?;
        } else {
            ensure!(
                self.embedding_profile.is_none() && self.query.is_none(),
                "Unexpected encoder pair"
            );
        }
        Ok(())
    }
}
