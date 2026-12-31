//! Executable approval state and immutable release activation invariants.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use uuid::Uuid;

use crate::domain::capabilities::{
    ApprovedRelease, CapabilityBinding, ExecutableBinding, ReleaseDigest,
    ReleaseKind, ReleaseSet,
};
use crate::domain::frontend::FrontendDescriptor;
use crate::domain::marketplace::InstallationValues;
use crate::domain::resource_capability::ResourceResolverSelection;

pub(crate) type CapabilityActivations =
    BTreeMap<String, BTreeMap<String, CapabilityActivation>>;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilityActivation {
    pub(crate) revision: Uuid,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) identity: Option<InstallationIdentity>,
    pub(crate) binding: ActivationBinding,
    pub(crate) active: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) installation: Option<InstallationValues>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(crate) dependency_pins: BTreeMap<String, Uuid>,
}

/// The first activation coordinates remain stable across a reviewed upgrade.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct InstallationIdentity {
    pub(crate) id: Uuid,
    pub(crate) version: String,
}

impl CapabilityActivation {
    /// Legacy active records already own the namespace of their revision.
    /// A legacy revocation overwrote that revision and cannot prove ownership.
    pub(crate) fn identity(
        &self,
        version: &str,
    ) -> Option<InstallationIdentity> {
        self.identity.clone().or_else(|| {
            self.active.then(|| InstallationIdentity {
                id: self.revision,
                version: version.to_owned(),
            })
        })
    }

    pub(crate) fn retire(&mut self, version: &str) {
        self.identity = self.identity(version);
        self.active = false;
        self.revision = Uuid::new_v4();
    }
}

impl ApprovedRelease {
    /// Never reuse a retained vault slot for a different disclosure policy.
    /// Keeping old slots declared also prevents reuse after an intermediate
    /// release removed their original declarations.
    pub(crate) fn accepts_data_from(&self, previous: &Self) -> Result<()> {
        ensure!(
            previous.composition_binding.is_none() ||
                self.composition_binding.is_some(),
            "Replacement would detach the approved composition"
        );
        ensure!(
            previous.scientific_binding.is_none() ||
                self.scientific_binding.is_some(),
            "Replacement would detach the approved scientific recipe"
        );
        let old = previous
            .frontend_json
            .as_deref()
            .map(FrontendDescriptor::parse)
            .transpose()?;
        let Some(old) =
            old.as_ref().and_then(FrontendDescriptor::business_context)
        else {
            return Ok(());
        };
        let next = self
            .frontend_json
            .as_deref()
            .map(FrontendDescriptor::parse)
            .transpose()?;
        let next = next
            .as_ref()
            .and_then(FrontendDescriptor::business_context)
            .context("Replacement would detach the business context")?;
        ensure!(
            (previous.ontology_binding.is_none() ||
                self.ontology_binding.is_some()) &&
                old.ontology_id == next.ontology_id &&
                old.vault.iter().all(|slot| next.vault.iter().any(
                    |candidate| {
                        slot.slot == candidate.slot &&
                            slot.kind == candidate.kind &&
                            slot.retention_days == candidate.retention_days &&
                            candidate.purposes.iter().all(|purpose| {
                                slot.purposes.contains(purpose)
                            })
                    }
                )),
            "Incompatible business context or vault declaration"
        );
        Ok(())
    }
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
            ) => {
                approved.frontend_json.is_none() &&
                    approved.marketplace_json.is_none() &&
                    approved.composition_binding.is_none() &&
                    previous == current
            },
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
    pub(crate) ontology_generation: Option<String>,
    pub(crate) state: CapabilityState,
    pub(crate) binding: Option<&'catalog ExecutableBinding>,
    pub(crate) frontend_json: Option<&'catalog str>,
    pub(crate) marketplace_json: Option<&'catalog str>,
    pub(crate) release_sha256: Option<&'catalog str>,
    pub(crate) installation: Option<InstallationValues>,
    pub(crate) revision: Option<Uuid>,
    pub(crate) identity: Option<InstallationIdentity>,
}

impl CapabilityResolution<'_> {
    /// Publication changes invalidate the live projection only. Restoring a
    /// valid source keeps both the installation and the activation epoch.
    pub(crate) fn require_publication(&mut self, generation: Option<String>) {
        self.ontology_generation = generation;
        if self.ontology_generation.is_none() {
            self.state = CapabilityState::Revoked;
            self.binding = None;
            self.frontend_json = None;
        }
    }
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

impl ReleaseSet {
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
            (Some(binding), Some(activation))
                if !activation.binding.matches(binding) =>
            {
                CapabilityState::Unapproved
            },
            (_, Some(activation)) if !activation.active => {
                CapabilityState::Revoked
            },
            (Some(_), Some(_))
                if version.is_some_and(|version| {
                    self.active_release(id, version, current)
                }) =>
            {
                CapabilityState::Active
            },
            (Some(_), Some(_)) => CapabilityState::Revoked,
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
        let active = binding.filter(|_| state == CapabilityState::Active);
        let approved_activation =
            activation.filter(|activation| {
                binding.is_some_and(|approved| {
                    activation.binding.matches(approved)
                }) && matches!(
                    state,
                    CapabilityState::Active | CapabilityState::Revoked
                )
            });
        CapabilityResolution {
            capability_id: id.to_owned(),
            version: version.map(str::to_owned),
            state,
            ontology_generation: None,
            kind: binding.map(|release| release.binding.kind()),
            binding: active.map(|release| &release.binding),
            frontend_json: active
                .and_then(|release| release.frontend_json.as_deref()),
            marketplace_json: binding
                .and_then(|release| release.marketplace_json.as_deref()),
            release_sha256: binding.map(|release| release.digest_hex.as_str()),
            installation: approved_activation
                .and_then(|row| row.installation.clone()),
            identity: approved_activation
                .and_then(|row| row.identity(version?)),
            revision: activation.map(|activation| activation.revision),
        }
    }

    pub(crate) fn approved_release(
        &self,
        id: &str,
        version: &str,
    ) -> Option<&ApprovedRelease> {
        self.approvals
            .get(id)?
            .get(version)
            .map(std::sync::Arc::as_ref)
    }

    pub(crate) fn active_release(
        &self,
        id: &str,
        version: &str,
        current: &CapabilityActivations,
    ) -> bool {
        DependencyCheck {
            catalog: self,
            current,
            decisions: BTreeMap::new(),
        }
        .active(id, version)
    }

    pub(crate) fn pin_dependencies(
        &self,
        approval: &ApprovedRelease,
        current: &CapabilityActivations,
    ) -> Result<BTreeMap<String, Uuid>> {
        let Some(schema) = &approval.installation else {
            return Ok(BTreeMap::new());
        };
        let mut check = DependencyCheck {
            catalog: self,
            current,
            decisions: BTreeMap::new(),
        };
        schema
            .dependencies()
            .map(|(id, version)| {
                ensure!(
                    check.active(id, version),
                    "An installation dependency is inactive or unapproved"
                );
                let revision = current
                    .get(id)
                    .and_then(|versions| versions.get(version))
                    .context("Missing installation dependency")?
                    .revision;
                Ok((id.to_owned(), revision))
            })
            .collect()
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
        Ok(!self.active_release(id, version, current) ||
            activation.revision != origin.revision)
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
            self.active_release(
                &selection.capability_id,
                &selection.capability_version,
                pinned
            ),
            "Published resource resolver activation is invalid"
        );
        Ok(activation.revision)
    }
}

struct DependencyCheck<'a> {
    catalog: &'a ReleaseSet,
    current: &'a CapabilityActivations,
    decisions: BTreeMap<(&'a str, &'a str), bool>,
}

impl<'a> DependencyCheck<'a> {
    fn active(&mut self, id: &'a str, version: &'a str) -> bool {
        let key = (id, version);
        if let Some(active) = self.decisions.get(&key) {
            return *active;
        }
        let catalog = self.catalog;
        let current = self.current;
        let Some(approval) = catalog.approved_release(id, version) else {
            return false;
        };
        let Some(activation) =
            current.get(id).and_then(|versions| versions.get(version))
        else {
            return false;
        };
        if !activation.active || !activation.binding.matches(approval) {
            return false;
        }

        // A recursive re-entry sees false, so malformed cycles fail closed.
        self.decisions.insert(key, false);
        let active = match (&approval.installation, &activation.installation) {
            (None, None) => activation.dependency_pins.is_empty(),
            (Some(schema), Some(values)) => {
                schema.verify_values(values).is_ok() &&
                    schema.dependencies().count() ==
                        activation.dependency_pins.len() &&
                    schema.dependencies().all(|(dependency, version)| {
                        let revision = current
                            .get(dependency)
                            .and_then(|versions| versions.get(version))
                            .map(|activation| &activation.revision);
                        revision.is_some() &&
                            revision ==
                                activation
                                    .dependency_pins
                                    .get(dependency) &&
                            self.active(dependency, version)
                    })
            },
            _ => false,
        };
        self.decisions.insert(key, active);
        active
    }
}

#[cfg(test)]
#[path = "../../tests/unit/frontend_activation.rs"]
mod tests;
