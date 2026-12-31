//! Reconcile checked GOL plans with the immutable executable projection.
//!
//! Only the compiler computes dependencies, subtyping, IFC joins and cycles.
//! Registry must still prove that these exact actions, effects and controls
//! are the ones installed. A plan alone grants no permission to dispatch.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::Flow;
use galadril_ontology::composition::{Plan, Step};
use galadril_ontology::semantic::Project;
use galadril_ontology::{OntologyId, QualifiedName, Version};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::domain::capabilities::{
    ApprovedRelease, ExecutableBinding, ReleaseSet, capability_namespace,
};
use crate::domain::ontology_binding::OntologyBinding;
use crate::domain::source_schema::valid_sha256;
use crate::domain::state::{GolBindingRecord, TenantState};

/// Operator approval for one complete, self-contained compilation unit.
/// A caller never gets to supply the source hash or the artifact location.
#[derive(
    Clone, Debug, Eq, Ord, PartialEq, PartialOrd, Serialize, Deserialize,
)]
#[serde(deny_unknown_fields)]
pub(crate) struct CompositionBinding {
    pub(crate) ontology_id: String,
    pub(crate) source_sha256: String,
}

impl CompositionBinding {
    pub(crate) fn validate(
        &self,
        id: &str,
        version: &str,
        binding: &ExecutableBinding,
    ) -> Result<()> {
        ensure!(
            matches!(binding, ExecutableBinding::Algorithm(_)) &&
                self.ontology_id.len() <= 128 &&
                self.ontology_id.parse::<OntologyId>().is_ok() &&
                valid_sha256(&self.source_sha256) &&
                id.parse::<QualifiedName>().is_ok() &&
                version.parse::<Version>().is_ok(),
            "Invalid executable composition approval"
        );
        Ok(())
    }
}

pub(crate) fn covered(project: &Project, floor: &Flow) -> bool {
    project.shapes().is_none_or(|schema| {
        schema
            .policies()
            .all(|policy| floor.dominates(&policy.flow))
    }) && project.composition().is_none_or(|plan| {
        plan.actions()
            .values()
            .all(|step| floor.dominates(&step.flow)) &&
            plan.ports()
                .values()
                .all(|port| floor.dominates(&port.flow))
    })
}

/// One tenant snapshot. Every retained installation must map to a
/// distinct action with its exact version in the global linked plan.
#[derive(Default)]
pub(crate) struct Selection<'a> {
    pub(crate) packages: BTreeSet<&'a CompositionBinding>,
    pub(crate) owners:
        BTreeMap<(&'a str, &'a str, &'a str), &'a OntologyBinding>,
    installed: Vec<(&'a str, &'a str)>,
}

impl ReleaseSet {
    pub(crate) fn composition_binding(
        &self,
        id: &str,
        version: &str,
    ) -> Option<&CompositionBinding> {
        self.approved_release(id, version)?
            .composition_binding
            .as_ref()
    }

    pub(crate) fn composed_node(
        &self,
        node: &Value,
    ) -> Option<&CompositionBinding> {
        self.composition_binding(
            node.get("capability_id")?.as_str()?,
            node.get("capability_version")?.as_str()?,
        )
    }

    pub(crate) fn installed_plans<'a>(
        &'a self,
        state: &TenantState,
    ) -> Result<Selection<'a>> {
        let mut selected = Selection::default();
        for (id, versions) in &self.approvals {
            for (version, release) in versions {
                if let Some(binding) = &release.composition_binding &&
                    self.active_release(
                        id,
                        version,
                        &state.capability_activations,
                    )
                {
                    ensure!(
                        release.submitted(id, version, state),
                        "Installation source no longer approved"
                    );
                    ensure!(
                        state
                            .ontologies
                            .get(&binding.ontology_id)
                            .is_some_and(|record| record
                                .deletion_base
                                .is_none()),
                        "Composition source unavailable"
                    );
                    if let Some(owner) = self.ontology_owner(id, version)? {
                        ensure!(
                            selected
                                .owners
                                .insert(owner.publication_key(), owner)
                                .is_none_or(|previous| previous == owner),
                            "Incompatible ontology owner approvals"
                        );
                    }
                    selected.installed.push((id, version));
                    selected.packages.insert(binding);
                }
            }
        }
        ensure!(
            selected.packages.len() <= 16,
            "Too many linked composition packages"
        );
        Ok(selected)
    }

    /// Check every action, including temporarily inactive successors. An
    /// unknown executable cannot be hidden behind a not-yet-active action.
    pub(crate) fn verify_plan(
        &self,
        binding: &CompositionBinding,
        package: &Plan,
        plan: &Plan,
        anchor: &Flow,
        anchor_key: &str,
        guard: &str,
    ) -> Result<()> {
        ensure!(
            plan.schema_digest().is_some(),
            "Executable composition requires a type schema"
        );
        ensure!(
            plan.bridges().is_empty(),
            "Unsupported executable transformation"
        );
        let mut recipe = None;
        for key in package.actions().keys() {
            let step =
                plan.actions().get(key).context("Missing linked action")?;
            let id = step.capability.as_str();
            let version = release_version(plan, step)?;
            let release = self
                .approved_release(id, &version)
                .context("Missing approved composition action")?;
            ensure!(
                step.plugin.as_str() == capability_namespace(id) &&
                    release.composition_binding.as_ref() == Some(binding),
                "Composition action differs from exact approved release"
            );
            ensure!(
                step.predecessors.len() <= 1,
                "Unsupported streaming join"
            );
            verify_projection(plan, step, release, anchor, guard)?;
            let fingerprint = release
                .scientific_binding
                .as_ref()
                .map(|binding| binding.verify(key, package, plan, anchor_key))
                .transpose()?;
            ensure!(
                recipe
                    .replace(fingerprint)
                    .is_none_or(|prior| prior == fingerprint),
                "Inconsistent scientific approvals in the same package"
            );
            verify_dependencies(plan, step, release)?;
            self.verify_parent_output(plan, step, binding)?;
        }
        Ok(())
    }

    // A linked result cannot be supplied by an external source or imported
    // under a different authority. Matching the complete package pin keeps
    // both transfer sites on the same live anchor, generation and schema.
    fn verify_parent_output(
        &self,
        plan: &Plan,
        step: &Step,
        binding: &CompositionBinding,
    ) -> Result<()> {
        let Some(input) = step
            .reads
            .keys()
            .next()
            .filter(|key| key.as_str().starts_with("algorithm_results."))
        else {
            return Ok(());
        };
        let parent = step
            .predecessors
            .first()
            .and_then(|key| plan.actions().get(key))
            .context("Result input requires its direct producer")?;
        ensure!(
            plan.ports().get(input).is_some_and(|port| !port.external) &&
                parent.writes.contains_key(input),
            "Result input must be the immediate predecessor output"
        );
        let version = release_version(plan, parent)?;
        ensure!(
            self.composition_binding(parent.capability.as_str(), &version) ==
                Some(binding),
            "Result input requires the same approved composition"
        );
        Ok(())
    }
}

impl Selection<'_> {
    pub(crate) fn verify_installed(&self, plan: &Plan) -> Result<()> {
        let mut actions = BTreeMap::new();
        for (key, action) in plan.actions() {
            ensure!(
                actions
                    .insert(action.capability.as_str(), (key, action))
                    .is_none(),
                "Ambiguous executable action"
            );
        }
        let mut installed = BTreeSet::new();
        for &(id, version) in &self.installed {
            let &(key, action) = actions.get(id).context(
                "Installed action is missing from approved composition",
            )?;
            ensure!(
                release_version(plan, action)? == version &&
                    installed.insert(key),
                "Mismatched installed release"
            );
        }
        for key in &installed {
            ensure!(
                plan.actions().get(*key).is_some_and(|action| {
                    action
                        .ancestors
                        .iter()
                        .all(|parent| installed.contains(parent))
                }),
                "Inactive operational predecessor"
            );
        }
        Ok(())
    }
}

fn release_version(plan: &Plan, step: &Step) -> Result<String> {
    Ok(plan
        .plugins()
        .get(&step.plugin)
        .context("Unknown plugin release")?
        .to_string())
}

fn verify_projection(
    plan: &Plan,
    step: &Step,
    release: &ApprovedRelease,
    anchor: &Flow,
    guard: &str,
) -> Result<()> {
    let ExecutableBinding::Algorithm(projection) = &release.binding else {
        anyhow::bail!("Composition requires executable algorithm");
    };
    let output = format!("algorithm_results.{}", projection.output_key);
    ensure!(
        step.reads
            .keys()
            .map(QualifiedName::as_str)
            .eq([projection.input_path.as_str()]) &&
            step.writes
                .keys()
                .map(QualifiedName::as_str)
                .eq([output.as_str()]) &&
            step.bridge.is_none(),
        "Executable effects differ from GOL contract"
    );
    ensure!(
        step.destination.as_str() == "kafka" &&
            step.purpose.as_str() == "pipeline_dispatch" &&
            step.obligations
                .iter()
                .map(QualifiedName::as_str)
                .eq([guard]) &&
            anchor.dominates(&step.flow),
        "Unsupported transfer guard or effective floor"
    );
    let version = Version::new(u64::from(projection.projection_version), 0, 0);
    for key in step.reads.keys().chain(step.writes.keys()) {
        let port = plan.ports().get(key).context("Missing projection port")?;
        ensure!(
            port.version == version &&
                port.obligation.as_str() == guard &&
                (port.external || port.flow.dominates(anchor)),
            "Projection version, operation or output floor mismatch"
        );
    }
    Ok(())
}

fn verify_dependencies(
    plan: &Plan,
    step: &Step,
    release: &ApprovedRelease,
) -> Result<()> {
    for parent in &step.predecessors {
        let predecessor =
            plan.actions().get(parent).context("Missing predecessor")?;
        let version = release_version(plan, predecessor)?;
        ensure!(
            release.installation.as_ref().is_some_and(|schema| schema
                .dependencies()
                .any(|entry| entry ==
                    (predecessor.capability.as_str(), version.as_str()))),
            "Operational predecessor requires an exact installation epoch"
        );
    }
    Ok(())
}

/// The publication is checked again after loading all linked packages.
pub(crate) struct PublishedPlan {
    pub(crate) generation: String,
    pub(crate) revision: String,
    pub(crate) anchor: String,
}

impl PublishedPlan {
    pub(crate) fn verify_block(
        &self,
        pin: &CompositionBinding,
        block: &Value,
        binding: &GolBindingRecord,
    ) -> Result<()> {
        ensure!(
            binding.generation == self.generation &&
                binding.source_revision == self.revision &&
                binding.ontology_id == pin.ontology_id &&
                binding.symbols.contains(&self.anchor) &&
                block.get("ontology_required").and_then(Value::as_bool) ==
                    Some(true) &&
                exact_transfer_parameters(block, &self.anchor),
            "Executable composition requires its exact live transfer anchor"
        );
        Ok(())
    }
}

// SDKs may serialize their scheduling defaults. Only inert scheduling
// metadata is equivalent to an absent value at this boundary.
fn exact_transfer_parameters(block: &Value, anchor: &str) -> bool {
    let Some(params) = block.get("params").and_then(Value::as_object) else {
        return false;
    };
    params
        .get("gol_transfer_symbol_key")
        .and_then(Value::as_str) ==
        Some(anchor) &&
        params.iter().all(|(key, value)| match key.as_str() {
            "gol_transfer_symbol_key" => true,
            "trigger" => value.as_str() == Some("manual"),
            "cron" => value.is_null(),
            "retry_policy" => value.as_object().is_some_and(|policy| {
                policy.iter().all(|(key, value)| match key.as_str() {
                    "max_retries" => value.as_u64() == Some(0),
                    "delay_seconds" => value.as_f64().is_some_and(|delay| {
                        delay.is_finite() && delay >= 0.0
                    }),
                    _ => false,
                })
            }),
            _ => false,
        })
}

fn direct_action(step: &Value) -> bool {
    step.get("type").and_then(Value::as_str) == Some("algorithm") &&
        step.get("branches").is_none_or(|value| {
            value.as_object().is_some_and(serde_json::Map::is_empty)
        }) &&
        [
            "model",
            "artifact_path",
            "model_requirement",
            "resource_resolver",
            "routing",
            "pipeline_ref",
        ]
        .iter()
        .all(|key| step.get(*key).is_none_or(Value::is_null))
}

/// Compares the operational graph after all linked pipelines are expanded.
/// The first profile accepts source roots and direct action predecessors.
/// A foreign intermediary cannot inject a hidden control dependency.
pub(crate) fn verify_graph(
    plan: &Plan,
    definition: &Value,
    catalog: &ReleaseSet,
) -> Result<()> {
    let steps = definition
        .get("pipeline")
        .and_then(Value::as_array)
        .context("Missing pipeline")?;
    let inputs = definition
        .get("sources")
        .and_then(Value::as_array)
        .context("Missing graph sources")?
        .iter()
        .filter_map(|s| s.get("id")?.as_str())
        .collect::<BTreeSet<_>>();
    let by_capability = plan
        .actions()
        .iter()
        .map(|(key, action)| (action.capability.as_str(), key))
        .collect::<BTreeMap<_, _>>();
    let mut actions = BTreeMap::new();
    let mut instances = BTreeSet::new();
    for step in steps {
        ensure!(
            catalog.composed_node(step).is_some() && direct_action(step),
            "Unlinked executable or indirect controls in a composed graph"
        );
        let block = step
            .get("step")
            .and_then(Value::as_str)
            .context("Missing action block")?;
        let id = step
            .get("capability_id")
            .and_then(Value::as_str)
            .context("Missing capability")?;
        let &key = by_capability
            .get(id)
            .context("Missing approved graph action")?;
        ensure!(
            instances.insert(key) && actions.insert(block, key).is_none(),
            "Repeated executable effect"
        );
    }
    for (key, action) in plan.actions() {
        ensure!(
            instances.contains(key) ||
                action
                    .predecessors
                    .iter()
                    .all(|parent| !instances.contains(parent)),
            "Missing required operational successor"
        );
    }
    for step in steps {
        if let Some(id) = step
            .get("step")
            .and_then(Value::as_str)
            .and_then(|block| actions.get(block))
        {
            let action =
                plan.actions().get(*id).context("Missing checked action")?;
            verify_inputs(step, action, &inputs, &actions)?;
        }
    }
    Ok(())
}

fn verify_inputs(
    step: &Value,
    action: &Step,
    inputs: &BTreeSet<&str>,
    actions: &BTreeMap<&str, &QualifiedName>,
) -> Result<()> {
    let edges = step
        .get("input_from")
        .and_then(Value::as_array)
        .context("Missing graph controls")?;
    if action.predecessors.is_empty() {
        ensure!(
            edges.len() == 1 &&
                edges
                    .first()
                    .and_then(Value::as_str)
                    .is_some_and(|key| inputs.contains(key)),
            "Composition root requires one external source"
        );
        return Ok(());
    }
    let incoming = edges
        .iter()
        .map(|edge| {
            edge.as_str()
                .and_then(|key| actions.get(key))
                .copied()
                .context("Unbound operational edge")
        })
        .collect::<Result<BTreeSet<_>>>()?;
    ensure!(
        edges.len() == incoming.len() &&
            action.predecessors.iter().eq(incoming),
        "Operational triggers differ from the checked plan"
    );
    Ok(())
}

#[cfg(test)]
mod tests;
