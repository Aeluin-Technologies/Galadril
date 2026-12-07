//! Tenant activation and immutable release resolution.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use uuid::Uuid;

use crate::capabilities::{
    ApprovedRelease, CapabilityBinding, ExecutableBinding,
    ExecutableCapabilityCatalog, ReleaseDigest, ReleaseKind,
    valid_capability_id, valid_capability_version,
};
use crate::domain::Registry;
use crate::resource_capability::ResourceResolverSelection;
use crate::storage::{RevisionStore, valid_tenant};

const MAX_ACTIVATIONS: usize = 1024;
const MAX_PAGE: u32 = 100;

pub(crate) type CapabilityActivations =
    BTreeMap<String, BTreeMap<String, CapabilityActivation>>;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilityActivation {
    revision: Uuid,
    binding: ActivationBinding,
    active: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(untagged)]
enum ActivationBinding {
    Fingerprint { release_sha256: ReleaseDigest },
    LegacyAlgorithm(CapabilityBinding),
}

impl ActivationBinding {
    fn matches(&self, approved: &ApprovedRelease) -> bool {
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

pub(crate) struct CapabilityPage<'catalog> {
    pub(crate) capabilities: Vec<CapabilityResolution<'catalog>>,
    pub(crate) next_page_token: Option<String>,
}

pub(crate) struct SetCapabilityActivation<'a> {
    pub(crate) tenant: &'a str,
    pub(crate) capability_id: &'a str,
    pub(crate) version: &'a str,
    pub(crate) active: bool,
    pub(crate) expected_revision: Option<Uuid>,
    pub(crate) actor: &'a str,
}

#[derive(Debug)]
pub(crate) struct ActivationConflict;

impl std::fmt::Display for ActivationConflict {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Executable capability activation changed")
    }
}

impl std::error::Error for ActivationConflict {}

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
    fn resolution<'catalog>(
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

impl<S: RevisionStore> Registry<S> {
    pub(crate) async fn resolve_executable_capability(
        &self,
        tenant: &str,
        id: &str,
        version: Option<&str>,
    ) -> Result<CapabilityResolution<'_>> {
        validate_selection(tenant, id, version)?;
        let snapshot = self.store.load(tenant, None).await?;
        Ok(self.executable_capabilities.resolution(
            id,
            version,
            &snapshot.state.capability_activations,
        ))
    }

    pub(crate) async fn list_executable_capabilities(
        &self,
        tenant: &str,
        limit: u32,
        page_token: Option<&str>,
    ) -> Result<CapabilityPage<'_>> {
        ensure!(valid_tenant(tenant), "Invalid executable capability tenant");
        ensure!(
            (1..=MAX_PAGE).contains(&limit),
            "Invalid executable capability page size"
        );
        let after = page_token.map(parse_page_token).transpose()?;
        let snapshot = self.store.load(tenant, None).await?;
        let current = &snapshot.state.capability_activations;
        let catalog = &self.executable_capabilities;
        let mut selections = BTreeSet::new();
        for (id, versions) in &catalog.legacy {
            selections.extend(
                versions
                    .iter()
                    .map(|version| (id.as_str(), version.as_deref())),
            );
        }
        for (id, versions) in &catalog.approvals {
            selections.extend(
                versions
                    .keys()
                    .map(|version| (id.as_str(), Some(version.as_str()))),
            );
        }
        for (id, versions) in current {
            selections.extend(
                versions
                    .keys()
                    .map(|version| (id.as_str(), Some(version.as_str()))),
            );
        }
        let mut entries = selections
            .into_iter()
            .filter(|key| after.is_none_or(|after| *key > after));
        let selected: Vec<_> =
            entries.by_ref().take(usize::try_from(limit)?).collect();
        let next_page_token = if entries.next().is_some() {
            selected.last().map(|(id, version)| {
                format!("{id}/{}", version.unwrap_or_default())
            })
        } else {
            None
        };
        Ok(CapabilityPage {
            capabilities: selected
                .into_iter()
                .map(|(id, version)| catalog.resolution(id, version, current))
                .collect(),
            next_page_token,
        })
    }

    pub(crate) async fn set_executable_capability_activation(
        &self,
        input: SetCapabilityActivation<'_>,
    ) -> Result<CapabilityResolution<'_>> {
        validate_selection(
            input.tenant,
            input.capability_id,
            Some(input.version),
        )?;
        ensure!(
            (1..=256).contains(&input.actor.len()) &&
                !input.actor.chars().any(char::is_control),
            "Invalid executable capability actor"
        );
        let snapshot = self.store.load(input.tenant, None).await?;
        let mut state = snapshot.state;
        let current = &mut state.capability_activations;
        let existing = current
            .get(input.capability_id)
            .and_then(|versions| versions.get(input.version));
        if existing.map(|activation| activation.revision) !=
            input.expected_revision
        {
            return Err(ActivationConflict.into());
        }
        let binding = if input.active {
            let approved = self
                .executable_capabilities
                .approvals
                .get(input.capability_id)
                .and_then(|versions| versions.get(input.version))
                .context("Executable capability is not approved")?;
            ensure!(
                existing.is_none_or(|activation| activation
                    .binding
                    .matches(approved)),
                "Executable capability artifact or projection changed under the same version"
            );
            ActivationBinding::Fingerprint {
                release_sha256: approved.digest,
            }
        } else {
            existing
                .context("Executable capability activation is unavailable")?
                .binding
                .clone()
        };
        if existing.is_some_and(|activation| activation.active == input.active)
        {
            return Ok(self.executable_capabilities.resolution(
                input.capability_id,
                Some(input.version),
                current,
            ));
        }
        ensure!(
            existing.is_some() ||
                current.values().map(BTreeMap::len).sum::<usize>() <
                    MAX_ACTIVATIONS,
            "Executable capability activation limit exceeded"
        );
        let activation = CapabilityActivation {
            revision: Uuid::new_v4(),
            binding,
            active: input.active,
        };
        current
            .entry(input.capability_id.to_owned())
            .or_default()
            .insert(input.version.to_owned(), activation);
        self.store
            .commit(
                input.tenant,
                &snapshot.revision_id,
                &state,
                input.actor,
                if input.active {
                    "Activate executable capability"
                } else {
                    "Revoke executable capability"
                },
            )
            .await?;
        Ok(self.executable_capabilities.resolution(
            input.capability_id,
            Some(input.version),
            &state.capability_activations,
        ))
    }
}

fn validate_selection(
    tenant: &str,
    id: &str,
    version: Option<&str>,
) -> Result<()> {
    ensure!(
        valid_tenant(tenant) &&
            valid_capability_id(id) &&
            version.is_none_or(valid_capability_version),
        "Invalid executable capability selection"
    );
    Ok(())
}

fn parse_page_token(token: &str) -> Result<(&str, Option<&str>)> {
    let (id, version) = token
        .split_once('/')
        .context("Invalid executable capability page token")?;
    let version = (!version.is_empty()).then_some(version);
    ensure!(
        valid_capability_id(id) &&
            version.is_none_or(valid_capability_version),
        "Invalid executable capability page token"
    );
    Ok((id, version))
}
