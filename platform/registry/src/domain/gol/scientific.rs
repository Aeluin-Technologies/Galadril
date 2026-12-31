//! Reconcile the compiler's complete scientific recipe with an approved
//! executable GOLM package. A binding is a host-reviewed mapping of each
//! named obligation to the same live transfer gate. It grants no access.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use galadril_ontology::composition::{Plan, Step};
use galadril_ontology::scientific::Compilation;
use galadril_ontology::{Name, QualifiedName};
use serde::Deserialize;

use super::linkage::CompositionBinding;
use crate::domain::activation::CapabilityActivations;
use crate::domain::capabilities::{
    ExecutableBinding, ReleaseSet, capability_namespace,
};

/// Preserve the original JSON string until the GOL parser has rejected
/// duplicate keys. The release digest commits the normalized compiler pin.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ScientificApproval {
    recipe: String,
    sha256: String,
    anchor: String,
    action: QualifiedName,
    implementation: QualifiedName,
    obligations: BTreeSet<QualifiedName>,
}

pub(crate) struct ScientificBinding {
    compilation: Compilation,
    anchor: String,
    action: QualifiedName,
}

impl ScientificApproval {
    pub(crate) fn approve(
        self,
        id: &str,
        version: &str,
        binding: &ExecutableBinding,
        package: Option<&CompositionBinding>,
    ) -> Result<ScientificBinding> {
        let ExecutableBinding::Algorithm(projection) = binding else {
            anyhow::bail!("Scientific approval requires an algorithm");
        };
        let package = package.context("Scientific approval requires GOLM")?;
        ensure!(
            projection.projection_version == 2 &&
                self.anchor.split_once("::").is_some_and(
                    |(ontology, name)| {
                        ontology == package.ontology_id &&
                            name.parse::<Name>().is_ok()
                    }
                ),
            "Invalid scientific projection or transfer anchor"
        );
        let compilation = Compilation::compile(self.recipe.as_bytes())
            .map_err(|_| anyhow::anyhow!("Invalid scientific recipe"))?;
        let step = compilation
            .plan()
            .actions()
            .get(&self.action)
            .context("Missing approved scientific action")?;
        ensure!(
            self.sha256 == compilation.fingerprint() &&
                self.obligations == step.obligations &&
                self.implementation == step.capability &&
                step.plugin.as_str() == capability_namespace(id) &&
                compilation.plugins().any(|(owner, release, digest)| {
                    owner == step.plugin.as_str() &&
                        release.to_string() == version &&
                        digest == projection.artifact_sha256
                }),
            "Unapproved scientific recipe, obligations or artifact"
        );
        verify_owners(&compilation, &self.action, step)?;
        Ok(ScientificBinding {
            compilation,
            anchor: self.anchor,
            action: self.action,
        })
    }
}

impl ScientificBinding {
    pub(crate) fn anchor(&self) -> &str {
        &self.anchor
    }

    pub(crate) fn commitment(&self) -> Result<Vec<u8>> {
        Ok(serde_json::to_vec(&(
            self.compilation.fingerprint(),
            &self.action,
            &self.anchor,
            self.compilation.certificate(),
        ))?)
    }

    /// The package is the complete reviewed configuration, including dormant
    /// successors. The active prefix is checked independently by Selection.
    pub(crate) fn verify(
        &self,
        key: &QualifiedName,
        package: &Plan,
        operational: &Plan,
        anchor: &str,
    ) -> Result<&str> {
        let plan = self.compilation.plan();
        ensure!(
            self.anchor == anchor &&
                self.action == *key &&
                package.actions().keys().eq(plan.actions().keys()) &&
                package.plugins() == plan.plugins() &&
                operational.actions().iter().all(|(other, action)| {
                    !plan.plugins().contains_key(&action.plugin) ||
                        plan.actions().contains_key(other)
                }),
            "Scientific actions differ from the approved package"
        );
        let step = operational
            .actions()
            .get(key)
            .context("Missing executable scientific action")?;
        let scientific = plan
            .actions()
            .get(key)
            .context("Missing scientific definition")?;
        ensure!(
            step.plugin == scientific.plugin &&
                step.flow.dominates(&scientific.flow) &&
                step.predecessors == scientific.predecessors,
            "Scientific predecessor or flow mismatch"
        );
        verify_input(plan, scientific, step)?;
        Ok(self.compilation.fingerprint())
    }
}

/// Even an external import or a permission marker can make an action
/// depend on a foreign owner without a producer edge. Require an explicit
/// predecessor in that case, so revoking the owner fences the dependent
/// through the same retained installation epochs as ordinary data edges.
fn verify_owners(
    compilation: &Compilation,
    key: &QualifiedName,
    step: &Step,
) -> Result<()> {
    let plan = compilation.plan();
    for owner in plan.plugins().keys() {
        ensure!(
            plan.actions()
                .values()
                .any(|action| action.plugin == *owner),
            "Scientific owner has no reviewed executable"
        );
        let dependents = compilation
            .dependents(owner.as_str())
            .context("Missing scientific impact analysis")?;
        if owner != &step.plugin && dependents.contains(key) {
            ensure!(
                step.ancestors.iter().any(|id| {
                    plan.actions()
                        .get(id)
                        .is_some_and(|ancestor| ancestor.plugin == *owner)
                }),
                "Foreign scientific owner lacks an installation epoch"
            );
        }
    }
    Ok(())
}

/// A control trigger alone cannot deliver a scientific predecessor result.
/// The existing executable projection checker verifies the exact producer,
/// output key and shared transfer anchor. Reject unsupported joins.
fn verify_input(plan: &Plan, scientific: &Step, step: &Step) -> Result<()> {
    let mut inputs = scientific.reads.keys().filter(|key| {
        !key.as_str()
            .strip_prefix("grant.")
            .is_some_and(|id| id.contains('.'))
    });
    let internal = inputs.next().is_some_and(|key| {
        plan.ports().get(key).is_some_and(|port| !port.external)
    });
    let parent = step
        .reads
        .keys()
        .any(|key| key.as_str().starts_with("algorithm_results."));
    ensure!(
        internal == parent &&
            inputs.next().is_none() &&
            scientific.writes.len() == 1,
        "Unsupported scientific input projection"
    );
    Ok(())
}

impl ReleaseSet {
    /// Retire the exact active descendants in the same tenant CAS as their
    /// predecessor. This never requires access to a potentially unavailable
    /// publication. Stale or withdrawn approvals still fail the ordinary
    /// activation epoch check, even if they cannot be matched here.
    pub(crate) fn retire_scientific_descendants(
        &self,
        id: &str,
        version: &str,
        current: &mut CapabilityActivations,
    ) {
        let Some(origin) = self.approved_release(id, version) else {
            return;
        };
        let Some(binding) = &origin.scientific_binding else {
            return;
        };
        if !self.active_release(id, version, current) {
            return;
        }
        let mut affected = Vec::new();
        for (candidate, versions) in &self.approvals {
            for (release, approval) in versions {
                if approval.composition_binding == origin.composition_binding &&
                    let Some(other) = &approval.scientific_binding &&
                    binding.compilation.fingerprint() ==
                        other.compilation.fingerprint() &&
                    binding
                        .compilation
                        .plan()
                        .actions()
                        .get(&other.action)
                        .is_some_and(|step| {
                            step.ancestors.contains(&binding.action)
                        }) &&
                    self.active_release(candidate, release, current)
                {
                    affected.push((candidate, release));
                }
            }
        }
        for (candidate, release) in affected {
            if let Some(row) = current
                .get_mut(candidate)
                .and_then(|versions| versions.get_mut(release))
            {
                row.retire(release);
            }
        }
    }
}
