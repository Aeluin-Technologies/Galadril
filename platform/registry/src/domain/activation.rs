//! Executable approval state and immutable release activation invariants.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use uuid::Uuid;

use crate::domain::capabilities::{
    ApprovedRelease, CapabilityBinding, ExecutableBinding,
    ExecutableCapabilityCatalog, ReleaseDigest, ReleaseKind,
};
use crate::domain::resource_capability::ResourceResolverSelection;

pub(crate) type CapabilityActivations =
    BTreeMap<String, BTreeMap<String, CapabilityActivation>>;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilityActivation {
    pub(crate) revision: Uuid,
    pub(crate) binding: ActivationBinding,
    pub(crate) active: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(untagged)]
pub(crate) enum ActivationBinding {
    Fingerprint { release_sha256: ReleaseDigest },
    LegacyAlgorithm(CapabilityBinding),
}

impl ActivationBinding {
    pub(crate) fn matches(&self, approved: &ApprovedRelease) -> bool {
        match (self, &approved.binding) {
            (Self::Fingerprint { release_sha256 }, _) => {
                *release_sha256 == approved.digest
            },
            (
                Self::LegacyAlgorithm(previous),
                ExecutableBinding::Algorithm(current),
            ) => previous == current,
            _ => false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum CapabilityState {
    Unmanaged,
    Inactive,
    Active,
    Revoked,
    Unapproved,
}

pub(crate) struct CapabilityResolution<'catalog> {
    pub(crate) capability_id: String,
    pub(crate) version: Option<String>,
    pub(crate) kind: Option<ReleaseKind>,
    pub(crate) state: CapabilityState,
    pub(crate) binding: Option<&'catalog ExecutableBinding>,
    pub(crate) revision: Option<Uuid>,
}

#[derive(Debug)]
pub(crate) struct PipelineReleaseRetired;

impl std::fmt::Display for PipelineReleaseRetired {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter
            .write_str("Pipeline executable capability activation retired")
    }
}

impl std::error::Error for PipelineReleaseRetired {}

impl ExecutableCapabilityCatalog {
    pub(crate) fn resolution<'catalog>(
        &'catalog self,
        id: &str,
        version: Option<&str>,
        current: &CapabilityActivations,
    ) -> CapabilityResolution<'catalog> {
        let tenant_versions = current.get(id);
        let activation =
            version.and_then(|version| tenant_versions?.get(version));
        let catalog_versions = self.approvals.get(id);
        let binding =
            version.and_then(|version| catalog_versions?.get(version));
        let state = match (binding, activation) {
            (_, Some(activation)) if !activation.active => {
                CapabilityState::Revoked
            },
            (Some(binding), Some(activation))
                if activation.binding.matches(binding) =>
            {
                CapabilityState::Active
            },
            (Some(_), None) => CapabilityState::Inactive,
            (None, None)
                if catalog_versions.is_none() &&
                    tenant_versions.is_none() &&
                    self.legacy.get(id).is_some_and(|versions| {
                        versions.contains(&version.map(str::to_owned))
                    }) =>
            {
                CapabilityState::Unmanaged
            },
            _ => CapabilityState::Unapproved,
        };
        CapabilityResolution {
            capability_id: id.to_owned(),
            version: version.map(str::to_owned),
            state,
            kind: binding.map(|release| release.binding.kind()),
            binding: binding
                .filter(|_| state == CapabilityState::Active)
                .map(|release| &release.binding),
            revision: activation.map(|activation| activation.revision),
        }
    }

    pub(crate) fn verify_activation(
        &self,
        definition: &Value,
        pinned: &CapabilityActivations,
        linked: &BTreeMap<String, CapabilityActivations>,
        current: &CapabilityActivations,
    ) -> Result<()> {
        let steps = definition
            .get("pipeline")
            .and_then(Value::as_array)
            .into_iter()
            .flatten();
        // A retired epoch cannot mask another invalid binding in the graph.
        let mut retired = false;
        for node in steps {
            let resource = ResourceResolverSelection::from_step(node)?;
            let uses_algorithm = node
                .get("capability_binding")
                .is_some_and(|binding| !binding.is_null());
            if !uses_algorithm && resource.is_none() {
                continue;
            }
            let origins = match node
                .pointer("/origin/revision_id")
                .and_then(Value::as_str)
            {
                Some(revision) => linked.get(revision).context(
                    "Linked executable activation snapshot unavailable",
                )?,
                None => pinned,
            };
            if uses_algorithm {
                retired |=
                    self.node_release_retired(node, origins, current)?;
            }
            if let Some(selected) = resource {
                self.resource_resolver(&selected)?;
                retired |= self.release_retired(
                    &selected.capability_id,
                    &selected.capability_version,
                    origins,
                    current,
                )?;
            }
        }
        for source in definition
            .get("sources")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            if self.source_selection(source)?.is_some() {
                retired |=
                    self.node_release_retired(source, pinned, current)?;
            }
        }
        if retired {
            return Err(PipelineReleaseRetired.into());
        }
        Ok(())
    }

    fn node_release_retired(
        &self,
        node: &Value,
        pinned: &CapabilityActivations,
        current: &CapabilityActivations,
    ) -> Result<bool> {
        let id = node
            .get("capability_id")
            .and_then(Value::as_str)
            .context("Executable capability identity is required")?;
        let version = node
            .get("capability_version")
            .and_then(Value::as_str)
            .context("Executable capability version is required")?;
        self.release_retired(id, version, pinned, current)
    }

    fn release_retired(
        &self,
        id: &str,
        version: &str,
        pinned: &CapabilityActivations,
        current: &CapabilityActivations,
    ) -> Result<bool> {
        let activation = self.matching_activation(id, version, current)?;
        let origin = self.matching_activation(id, version, pinned)?;
        ensure!(
            origin.active,
            "Published executable capability activation is invalid"
        );
        Ok(!activation.active || activation.revision != origin.revision)
    }

    fn matching_activation<'a>(
        &self,
        id: &str,
        version: &str,
        activations: &'a CapabilityActivations,
    ) -> Result<&'a CapabilityActivation> {
        let approved = self
            .approvals
            .get(id)
            .and_then(|versions| versions.get(version))
            .context("Executable capability is not approved")?;
        let activation = activations
            .get(id)
            .and_then(|versions| versions.get(version))
            .context("Executable capability activation is missing")?;
        ensure!(
            activation.binding.matches(approved),
            "Executable capability activation does not match the approved release"
        );
        Ok(activation)
    }

    pub(crate) fn resource_resolver_epoch(
        &self,
        selection: &ResourceResolverSelection,
        pinned: &CapabilityActivations,
    ) -> Result<Uuid> {
        let activation = self.matching_activation(
            &selection.capability_id,
            &selection.capability_version,
            pinned,
        )?;
        ensure!(
            activation.active,
            "Published resource resolver activation is invalid"
        );
        Ok(activation.revision)
    }
}
