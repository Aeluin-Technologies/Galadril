//! Pipeline bindings to exact GOL publications and approved resolver releases.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use chrono::Utc;
use galadril_ontology::authorization::{Operation, Route};
use serde_json::Value;
use sha2::{Digest, Sha256};
use uuid::Uuid;

use crate::application::ports::revision::RevisionStore;
use crate::application::registry::{AdmittedPipeline, Registry};
use crate::domain::gol::{symbol_key, validate_gol_identity};
use crate::domain::identity::{valid_tenant, validate_identity};
use crate::domain::resource_capability::{
    ResourceResolverBinding, ResourceResolverSelection,
};
use crate::domain::state::{GolBindingRecord, TenantState};

pub(crate) struct RuntimeResourceResolver<'a> {
    pub(crate) selected: ResourceResolverSelection,
    pub(crate) release: &'a ResourceResolverBinding,
    pub(crate) activation_revision: Uuid,
    pub(crate) publication_sha256: String,
}

pub(crate) struct RuntimeGolBinding<'a> {
    pub(crate) binding: GolBindingRecord,
    pub(crate) projection_publication_sha256: Option<String>,
    pub(crate) resource_resolver: Option<RuntimeResourceResolver<'a>>,
}

/// Match Vision's immutable definition bytes. A flattened nested step
/// commits to the whole root before resolving its individual origin.
fn projection_digest(
    step: &Value,
    definition: &Value,
) -> Result<Option<String>> {
    let Some(binding) = step
        .get("capability_binding")
        .filter(|value| !value.is_null())
    else {
        return Ok(None);
    };
    match (
        binding.get("projection_version").and_then(Value::as_u64),
        binding.get("gol_projection_sha256"),
    ) {
        (Some(1), None) => Ok(None),
        (Some(2), Some(Value::String(pin)))
            if crate::domain::source_schema::valid_sha256(pin) =>
        {
            Ok(Some(format!(
                "{:x}",
                Sha256::digest(serde_json::to_vec(definition)?)
            )))
        },
        _ => anyhow::bail!("Invalid published projection"),
    }
}

impl<S: RevisionStore> Registry<S> {
    /// Captures the manifest's current source and candidate pins for a block.
    pub(crate) async fn capture_gol_binding(
        &self,
        tenant: &str,
        binding: &mut GolBindingRecord,
    ) -> Result<()> {
        validate_gol_identity(tenant, &binding.ontology_id)?;
        ensure!(
            self.store
                .load(tenant, None)
                .await?
                .state
                .ontologies
                .get(&binding.ontology_id)
                .is_some_and(|record| record.deletion_base.is_none()),
            "ontology unavailable"
        );
        let config = self
            .gol
            .as_ref()
            .context("approved GOL publication configuration unavailable")?;
        let archive = config
            .artifacts
            .package(tenant, &binding.ontology_id)
            .await?
            .open()
            .await?;
        ensure!(
            config.approves(archive.as_ref()),
            "GOL archive profile changed"
        );
        let candidates = archive
            .provenance()
            .context("published GOL provenance unavailable")?
            .candidates
            .iter()
            .map(symbol_key)
            .collect::<BTreeSet<_>>();
        if binding.symbols.is_empty() {
            binding.symbols = candidates.iter().cloned().collect();
        }
        ensure!(
            !binding.symbols.is_empty() &&
                binding.symbols.len() <= 4096 &&
                binding
                    .symbols
                    .iter()
                    .all(|symbol| candidates.contains(symbol)),
            "invalid GOL symbol selection"
        );
        binding.generation = archive.generation().to_string();
        binding.source_revision = archive
            .provenance()
            .context("published GOL provenance unavailable")?
            .source_revision
            .to_string();
        Ok(())
    }

    /// Checks the exact generation before releasing a pipeline that uses it.
    pub(crate) async fn check_active_gol_bindings<'a>(
        &self,
        tenant: &str,
        bindings: impl Iterator<Item = &'a GolBindingRecord>,
    ) -> Result<()> {
        let mut checked = BTreeSet::new();
        for binding in bindings {
            if !checked.insert((
                &binding.ontology_id,
                &binding.generation,
                &binding.source_revision,
            )) {
                continue;
            }
            let config = self.gol.as_ref().context(
                "approved GOL publication configuration unavailable",
            )?;
            let archive = match config
                .artifacts
                .package(tenant, &binding.ontology_id)
                .await?
                .open_generation(binding.generation.parse()?)
                .await
            {
                Ok(archive) => archive,
                Err(error) => {
                    tracing::warn!(
                        event.name =
                            "registry.pipeline.gol_generation_unavailable"
                    );
                    return Err(error)
                        .context("bound GOL generation unavailable");
                },
            };
            ensure!(
                config.approves(archive.as_ref()),
                "GOL archive profile changed"
            );
            ensure!(
                archive.provenance().is_some_and(|provenance| {
                    provenance.source_revision.as_ref() ==
                        binding.source_revision.as_str()
                }),
                "bound GOL source revision mismatch"
            );
        }
        Ok(())
    }

    pub(crate) async fn check_published_resource_resolvers(
        &self,
        tenant: &str,
        state: &TenantState,
        pipeline: &str,
        definition: &Value,
    ) -> Result<()> {
        for step in definition
            .get("pipeline")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            if let Some(selected) = ResourceResolverSelection::from_step(step)?
            {
                let block = step
                    .get("step")
                    .and_then(Value::as_str)
                    .context("Resource resolver block identity unavailable")?;
                let binding = state.bindings.get(&TenantState::binding_key(pipeline, block))
                    .context("Resource resolver requires an exact GOL block binding")?;
                let release = self
                    .executable_capabilities
                    .for_tenant(tenant)
                    .resource_resolver(&selected)?;
                self.check_resource_resolver_transfer(
                    tenant, binding, release,
                )
                .await?;
            }
        }
        Ok(())
    }

    async fn check_resource_resolver_transfer(
        &self,
        tenant: &str,
        binding: &GolBindingRecord,
        release: &ResourceResolverBinding,
    ) -> Result<()> {
        ensure!(
            binding.symbols.contains(&release.transfer_symbol),
            "Resource resolver transfer symbol is outside the block binding"
        );
        let config = self
            .gol
            .as_ref()
            .context("approved GOL publication configuration unavailable")?;
        let archive = config
            .artifacts
            .package(tenant, &binding.ontology_id)
            .await?
            .open_generation(binding.generation.parse()?)
            .await
            .context("Resource resolver GOL generation unavailable")?;
        ensure!(
            config.approves(archive.as_ref()),
            "GOL archive profile changed"
        );
        let provenance = archive
            .provenance()
            .context("Resource resolver GOL provenance unavailable")?;
        ensure!(
            provenance.source_revision.as_ref() == binding.source_revision,
            "Resource resolver GOL source revision mismatch"
        );
        let target = provenance.candidates.iter()
            .find(|candidate| symbol_key(candidate) == release.transfer_symbol)
            .context("Resource resolver transfer symbol is unavailable in the pinned archive")?;
        let route = Route::new(target.clone(), Operation::Transfer);
        let has_permissions = archive
            .has_local_permissions(&route)
            .await
            .context("Resource resolver requires a compiled Transfer route")?;
        ensure!(
            has_permissions,
            "Resource resolver requires explicit compiled Transfer permissions"
        );
        Ok(())
    }

    /// Atomically stores the selected immutable generation with pipeline
    /// state.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identities, a stale tenant head, a
    /// missing pipeline or block, unavailable publication or provenance, an
    /// invalid symbol selection, or a storage read or commit failure.
    pub async fn put_binding(
        &self,
        tenant: &str,
        expected: &str,
        mut binding: GolBindingRecord,
    ) -> Result<(GolBindingRecord, String)> {
        validate_identity(tenant, &binding.pipeline_id)?;
        validate_identity(tenant, &binding.block_id)?;
        let mut snapshot = self.store.load(tenant, None).await?;
        ensure!(
            snapshot.revision_id == expected,
            "registry revision changed"
        );
        let pipeline = snapshot
            .state
            .pipelines
            .get(&binding.pipeline_id)
            .context("pipeline unavailable")?;
        ensure!(
            pipeline
                .definition
                .get("pipeline")
                .and_then(serde_json::Value::as_array)
                .is_some_and(|steps| steps.iter().any(|step| step
                    .get("step")
                    .and_then(serde_json::Value::as_str) ==
                    Some(&binding.block_id))),
            "pipeline block unavailable"
        );
        self.capture_gol_binding(tenant, &mut binding).await?;
        binding.updated_at_ms = Utc::now().timestamp_millis();
        snapshot.state.bindings.insert(
            TenantState::binding_key(&binding.pipeline_id, &binding.block_id),
            binding.clone(),
        );
        let revision = self
            .store
            .commit(
                tenant,
                expected,
                &snapshot.state,
                "registry",
                "Bind GOL generation",
            )
            .await?;
        Ok((binding, revision))
    }

    /// Lists immutable generation selections without disclosing ontology IR.
    /// The result count is capped at 100.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid tenant ID or failure to load the
    /// requested tenant revision or current head.
    pub async fn list_bindings(
        &self,
        tenant: &str,
        pipeline: Option<&str>,
        revision: Option<&str>,
        limit: usize,
    ) -> Result<Vec<GolBindingRecord>> {
        ensure!(valid_tenant(tenant), "invalid tenant ID");
        let snapshot = self.store.load(tenant, revision).await?;
        Ok(snapshot
            .state
            .bindings
            .into_values()
            .filter(|binding| {
                pipeline.is_none_or(|id| binding.pipeline_id == id)
            })
            .take(limit.min(100))
            .collect())
    }

    /// Resolves a deployed root's compiled block to its owning revision.
    ///
    /// # Errors
    ///
    /// Returns an error if the root revision cannot be admitted or compiled,
    /// the block is absent, a linked block's compiler-provided origin is
    /// incomplete, or the owning revision or its binding cannot be loaded.
    pub async fn gol_binding(
        &self,
        tenant: &str,
        pipeline: &str,
        revision: &str,
        block: &str,
    ) -> Result<GolBindingRecord> {
        Ok(self
            .runtime_gol_binding(tenant, pipeline, revision, block)
            .await?
            .binding)
    }

    pub(crate) async fn runtime_gol_binding(
        &self,
        tenant: &str,
        pipeline: &str,
        revision: &str,
        block: &str,
    ) -> Result<RuntimeGolBinding<'_>> {
        let admitted = self.admit_pipeline(tenant, pipeline, revision).await?;
        self.compiled_gol_binding(admitted, block).await
    }

    /// Consume the checked root and reuse its snapshot only for local steps.
    /// A compiler-supplied origin still resolves its own pinned revision.
    pub(crate) async fn compiled_gol_binding(
        &self,
        admitted: AdmittedPipeline<'_>,
        block: &str,
    ) -> Result<RuntimeGolBinding<'_>> {
        let (tenant, pipeline, record, pinned) = admitted.into_parts();
        let definition = &record.definition;
        let step = definition
            .get("pipeline")
            .and_then(Value::as_array)
            .and_then(|steps| {
                steps.iter().find(|step| {
                    step.get("step").and_then(Value::as_str) == Some(block)
                })
            })
            .context("GOL runtime block unavailable")?;
        let projection_publication_sha256 =
            projection_digest(step, definition)?;
        let (pipeline, mut snapshot, block) = match step.get("origin") {
            None | Some(Value::Null) => (pipeline, pinned, block),
            Some(origin) => {
                let part = |key| {
                    origin
                        .get(key)
                        .and_then(Value::as_str)
                        .context("GOL block origin unavailable")
                };
                let revision = part("revision_id")?;
                let child = part("pipeline_id")?;
                let step_id = part("block_id")?;
                drop(pinned);
                let owner = self.store.load(tenant, Some(revision)).await?;
                ensure!(
                    owner.revision_id == revision,
                    "unexpected origin revision"
                );
                (child, owner, step_id)
            },
        };
        let binding = snapshot
            .state
            .bindings
            .remove(&TenantState::binding_key(pipeline, block))
            .context("GOL binding unavailable")?;
        let resource_resolver = if let Some(selected) =
            ResourceResolverSelection::from_step(step)?
        {
            let release = self
                .executable_capabilities
                .for_tenant(tenant)
                .resource_resolver(&selected)?;
            let activation_revision = self
                .executable_capabilities
                .for_tenant(tenant)
                .resource_resolver_epoch(
                    &selected,
                    &snapshot.state.capability_activations,
                )?;
            self.check_resource_resolver_transfer(tenant, &binding, release)
                .await?;
            Some(RuntimeResourceResolver {
                selected,
                release,
                activation_revision,
                publication_sha256: format!(
                    "{:x}",
                    Sha256::digest(serde_json::to_vec(definition)?)
                ),
            })
        } else {
            None
        };
        Ok(RuntimeGolBinding {
            projection_publication_sha256,
            binding,
            resource_resolver,
        })
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn only_a_sealed_projection_binds_the_whole_runtime_definition()
    -> Result<()> {
        let step = json!({"capability_binding":{
            "projection_version":2, "gol_projection_sha256":"a".repeat(64)
        }});
        let definition = json!({"pipeline":[step], "name":"current"});
        let wire = serde_json::to_vec(&definition)?;
        let approved = projection_digest(&step, &definition)?;
        assert_eq!(approved, Some(format!("{:x}", Sha256::digest(wire))));
        let other = json!({"pipeline":[step],"name":"new"});
        assert_ne!(approved, projection_digest(&step, &other)?);
        for legacy in [
            json!({}),
            json!({"capability_binding":{"projection_version":1}}),
        ] {
            assert_eq!(projection_digest(&legacy, &definition)?, None);
        }
        for invalid in [
            json!({"projection_version":1,"gol_projection_sha256":"a".repeat(64)}),
            json!({"projection_version":2}),
            json!({"projection_version":2,"gol_projection_sha256":"x"}),
            json!({"projection_version":3}),
        ] {
            assert!(
                projection_digest(
                    &json!({"capability_binding":invalid}),
                    &definition
                )
                .is_err()
            );
        }
        Ok(())
    }
}
