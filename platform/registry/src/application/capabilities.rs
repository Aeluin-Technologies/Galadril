//! Tenant activation and immutable release resolution.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use uuid::Uuid;

use crate::application::ports::revision::RevisionStore;
use crate::application::registry::Registry;
use crate::domain::activation::{
    ActivationBinding, CapabilityActivation, CapabilityActivations,
    CapabilityResolution, InstallationIdentity,
};
use crate::domain::capabilities::{
    ApprovedRelease, ReleaseSet, valid_capability_id, valid_capability_version,
};
use crate::domain::identity::valid_tenant;
use crate::domain::marketplace::InstallationValues;
use crate::domain::plugin_archive::PluginArchiveReceipt;
use crate::domain::source_schema::valid_sha256;
use crate::domain::state::TenantState;

const MAX_ACTIVATIONS: usize = 1024;
const MAX_PAGE: u32 = 100;

pub(crate) struct CapabilityPage<'catalog> {
    pub(crate) capabilities: Vec<CapabilityResolution<'catalog>>,
    pub(crate) next_page_token: Option<String>,
    pub(crate) pending_archives: Vec<PluginArchiveReceipt>,
}

#[derive(Clone, Copy, Eq, PartialEq)]
pub(crate) enum ActivationTransition {
    Activate,
    Resume,
    Revoke,
}

pub(crate) struct SetCapabilityActivation<'a> {
    pub(crate) tenant: &'a str,
    pub(crate) capability_id: &'a str,
    pub(crate) version: &'a str,
    pub(crate) transition: ActivationTransition,
    pub(crate) expected_revision: Option<Uuid>,
    pub(crate) actor: &'a str,
    pub(crate) installation_json: Option<&'a str>,
    pub(crate) expected_release_sha256: Option<&'a str>,
    pub(crate) replacement: Option<Replacement<'a>>,
}

pub(crate) struct Replacement<'a> {
    pub(crate) version: &'a str,
    pub(crate) revision: Uuid,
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

impl<S: RevisionStore> Registry<S> {
    async fn capability_state(&self, tenant: &str) -> Result<TenantState> {
        // Browsing an approved catalog must not initialize a tenant
        // repository.
        if !self.store.tenant_exists(tenant).await? {
            return Ok(TenantState::default());
        }
        let snapshot = self.store.load(tenant, None).await?;
        Ok(snapshot.state)
    }

    pub(crate) async fn resolve_executable_capability(
        &self,
        tenant: &str,
        id: &str,
        version: Option<&str>,
    ) -> Result<CapabilityResolution<'_>> {
        validate_selection(tenant, id, version)?;
        let state = self.capability_state(tenant).await?;
        let catalog = self.executable_capabilities.for_tenant(tenant);
        if let Some(version) = version {
            require_submission(catalog, id, version, &state)?;
        }
        let mut resolution =
            catalog.resolution(id, version, &state.capability_activations);
        if resolution.binding.is_some() &&
            let Some(version) = version &&
            let Some(owner) = catalog.ontology_owner(id, version)?
        {
            resolution.require_publication(
                self.approved_generation(tenant, owner).await?,
            );
        }
        if resolution.binding.is_some() &&
            version.is_some_and(|v| {
                catalog.composition_binding(id, v).is_some()
            }) &&
            self.installed_composition(tenant, &state).await.is_err()
        {
            resolution.require_publication(None);
        }
        Ok(resolution)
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
        let state = self.capability_state(tenant).await?;
        let current = &state.capability_activations;
        let catalog = self.executable_capabilities.for_tenant(tenant);
        // A submission is never an executable selection. Keep the bounded
        // review queue separate from capability pagination and activation.
        let mut pending_archives = Vec::new();
        if after.is_none() {
            for (digest, record) in &state.plugin_archives {
                let receipt = &record.receipt;
                if receipt.sha256 != *digest ||
                    !self
                        .executable_capabilities
                        .permits_archive(tenant, receipt)
                {
                    continue;
                }
                let listed = receipt.capabilities.iter().any(|id| {
                    catalog.approved_release(id, &receipt.version).is_some_and(
                        |release| {
                            release.marketplace_json.is_some() &&
                                release.submitted(
                                    id,
                                    &receipt.version,
                                    &state,
                                )
                        },
                    )
                });
                if !listed {
                    pending_archives.push(receipt.clone());
                }
            }
        }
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
            .filter(|key| after.is_none_or(|after| *key > after))
            .filter(|(id, version)| {
                version.is_none_or(|value| {
                    catalog.approved_release(id, value).is_none_or(|release| {
                        release.submitted(id, value, &state)
                    })
                })
            });
        let selected: Vec<_> =
            entries.by_ref().take(usize::try_from(limit)?).collect();
        let next_page_token = if entries.next().is_some() {
            selected.last().map(|(id, version)| {
                format!("{id}/{}", version.unwrap_or_default())
            })
        } else {
            None
        };
        let mut capabilities = Vec::with_capacity(selected.len());
        let mut publications = BTreeMap::new();
        let mut composition_ready = None;
        for (id, version) in selected {
            let mut row = catalog.resolution(id, version, current);
            if row.binding.is_some() &&
                let Some(version) = version &&
                let Some(owner) = catalog.ontology_owner(id, version)?
            {
                let key = owner.publication_key();
                let generation = match publications.entry(key) {
                    std::collections::btree_map::Entry::Occupied(slot) => {
                        slot.into_mut()
                    },
                    std::collections::btree_map::Entry::Vacant(slot) => slot
                        .insert(
                            self.approved_generation(tenant, owner).await?,
                        ),
                };
                row.require_publication(generation.clone());
            }
            if row.binding.is_some() &&
                version.is_some_and(|v| {
                    catalog.composition_binding(id, v).is_some()
                })
            {
                let ready = match composition_ready {
                    Some(value) => value,
                    None => {
                        let available = self
                            .installed_composition(tenant, &state)
                            .await
                            .is_ok();
                        composition_ready = Some(available);
                        available
                    },
                };
                if !ready {
                    row.require_publication(None);
                }
            }
            capabilities.push(row);
        }
        Ok(CapabilityPage {
            pending_archives,
            capabilities,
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
        validate_transition(&input)?;
        let catalog = self.executable_capabilities.for_tenant(input.tenant);
        let composed = input.transition != ActivationTransition::Revoke &&
            catalog
                .composition_binding(input.capability_id, input.version)
                .is_some();
        let _publication_guard = if composed {
            ensure!(
                input.expected_release_sha256.is_some(),
                "Exact composition approval required"
            );
            Some(self.gol_mutation(input.tenant).await?)
        } else {
            None
        };
        if !self.store.tenant_exists(input.tenant).await? {
            ensure!(!composed, "Composition package unavailable");
            require_submission(
                catalog,
                input.capability_id,
                input.version,
                &TenantState::default(),
            )?;
            // Validate against the cold state before provisioning storage.
            // Then reload the real head to fence concurrent first writes.
            apply_transition(
                catalog,
                &input,
                &mut CapabilityActivations::new(),
            )?;
            self.store.ensure_tenant(input.tenant).await?;
        }
        let snapshot = self.store.load(input.tenant, None).await?;
        let mut state = snapshot.state;
        if input.transition != ActivationTransition::Revoke {
            require_submission(
                catalog,
                input.capability_id,
                input.version,
                &state,
            )?;
        }
        let changed = apply_transition(
            catalog,
            &input,
            &mut state.capability_activations,
        )?;
        if input.transition != ActivationTransition::Revoke &&
            let Some(owner) = catalog
                .ontology_owner(input.capability_id, input.version)? &&
            !owner.owns(input.capability_id)
        {
            self.approved_generation(input.tenant, owner)
                .await?
                .context("Missing approved package publication")?;
        }
        if composed {
            self.installed_composition(input.tenant, &state).await?;
        }
        if changed {
            let message = if input.replacement.is_some() {
                "Replace executable capability version"
            } else if input.transition == ActivationTransition::Resume {
                "Resume retained executable capability installation"
            } else if input.transition == ActivationTransition::Activate {
                "Activate or configure executable capability"
            } else {
                "Revoke executable capability"
            };
            self.store
                .commit(
                    input.tenant,
                    &snapshot.revision_id,
                    &state,
                    input.actor,
                    message,
                )
                .await?;
        }
        Ok(catalog.resolution(
            input.capability_id,
            Some(input.version),
            &state.capability_activations,
        ))
    }
}

fn require_submission(
    catalog: &ReleaseSet,
    id: &str,
    version: &str,
    state: &TenantState,
) -> Result<()> {
    ensure!(
        catalog
            .approved_release(id, version)
            .is_none_or(|release| release.submitted(id, version, state)),
        "Executable capability is not approved"
    );
    Ok(())
}

fn validate_transition(input: &SetCapabilityActivation<'_>) -> Result<()> {
    ensure!(
        input.transition != ActivationTransition::Revoke ||
            (input.installation_json.is_none() &&
                input.replacement.is_none()),
        "Revocation cannot configure or replace a release"
    );
    ensure!(
        input.expected_release_sha256.is_none_or(valid_sha256),
        "Invalid expected release digest"
    );
    ensure!(
        input.transition != ActivationTransition::Resume ||
            (input.expected_revision.is_some() &&
                input.replacement.is_none()),
        "Invalid installation recovery request"
    );
    if let Some(replacement) = &input.replacement {
        ensure!(
            valid_capability_version(replacement.version) &&
                replacement.version != input.version,
            "Invalid replacement version"
        );
    }
    Ok(())
}

fn apply_transition(
    catalog: &ReleaseSet,
    input: &SetCapabilityActivation<'_>,
    current: &mut CapabilityActivations,
) -> Result<bool> {
    let existing = current
        .get(input.capability_id)
        .and_then(|versions| versions.get(input.version));
    if existing.map(|activation| activation.revision) !=
        input.expected_revision
    {
        return Err(ActivationConflict.into());
    }
    let activation = if input.transition != ActivationTransition::Revoke {
        create_activation(catalog, input, existing, current)?
    } else {
        let mut previous = existing
            .context("Executable capability activation is unavailable")?
            .clone();
        previous.retire(input.version);
        previous
    };

    if input.replacement.is_none() &&
        existing.is_some_and(|existing| {
            existing.active == activation.active &&
                existing.installation == activation.installation &&
                existing.dependency_pins == activation.dependency_pins
        })
    {
        return Ok(false);
    }
    ensure!(
        existing.is_some() ||
            current.values().map(BTreeMap::len).sum::<usize>() <
                MAX_ACTIVATIONS,
        "Executable capability activation limit exceeded"
    );
    if let Some(previous) = input
        .replacement
        .as_ref()
        .map(|source| source.version)
        .or_else(|| existing.map(|_| input.version))
    {
        catalog.retire_scientific_descendants(
            input.capability_id,
            previous,
            current,
        );
    }
    if let Some(replacement) = &input.replacement {
        let old_active = catalog.active_release(
            input.capability_id,
            replacement.version,
            current,
        );
        let previous = current
            .get_mut(input.capability_id)
            .and_then(|versions| versions.get_mut(replacement.version))
            .filter(|previous| {
                old_active && previous.revision == replacement.revision
            })
            .ok_or(ActivationConflict)?;
        previous.retire(replacement.version);
        // Ownership moves in this same tenant commit. The retired version
        // may only start another isolated installation.
        previous.identity = None;
    }
    current
        .entry(input.capability_id.to_owned())
        .or_default()
        .insert(input.version.to_owned(), activation);
    ensure!(
        input.transition == ActivationTransition::Revoke ||
            catalog.active_release(
                input.capability_id,
                input.version,
                current
            ),
        "Replacement would invalidate an installation dependency"
    );
    Ok(true)
}

fn create_activation(
    catalog: &ReleaseSet,
    input: &SetCapabilityActivation<'_>,
    existing: Option<&CapabilityActivation>,
    current: &CapabilityActivations,
) -> Result<CapabilityActivation> {
    let approved = catalog
        .approved_release(input.capability_id, input.version)
        .context("Executable capability is not approved")?;
    if input
        .expected_release_sha256
        .is_some_and(|expected| expected != approved.digest_hex.as_str())
    {
        return Err(ActivationConflict.into());
    }
    ensure!(
        approved.installation.is_none() ||
            input.expected_release_sha256.is_some(),
        "Expected release digest is required for installation"
    );
    ensure!(
        existing.is_none_or(|activation| activation.binding.matches(approved)),
        "Executable capability artifact or projection changed under the same version"
    );

    let installation =
        select_installation(approved, existing, input.installation_json)?;
    let dependency_pins = catalog.pin_dependencies(approved, current)?;
    let revision = Uuid::new_v4();
    let identity = select_identity(
        catalog, input, approved, existing, current, revision,
    )?;
    Ok(CapabilityActivation {
        revision,
        identity: Some(identity),
        binding: ActivationBinding::Fingerprint {
            release_sha256: approved.digest,
        },
        active: true,
        installation,
        dependency_pins,
    })
}

fn select_identity(
    catalog: &ReleaseSet,
    input: &SetCapabilityActivation<'_>,
    approved: &ApprovedRelease,
    existing: Option<&CapabilityActivation>,
    current: &CapabilityActivations,
    revision: Uuid,
) -> Result<InstallationIdentity> {
    if let Some(replacement) = &input.replacement {
        ensure!(
            existing
                .is_none_or(|target| target.identity(input.version).is_none()),
            "Replacement would overwrite a separate installation"
        );
        let source = current
            .get(input.capability_id)
            .and_then(|versions| versions.get(replacement.version))
            .filter(|row| row.active && row.revision == replacement.revision)
            .ok_or(ActivationConflict)?;
        let prior = catalog
            .approved_release(input.capability_id, replacement.version)
            .context("Missing approved replacement source")?;
        approved.accepts_data_from(prior)?;
        return source
            .identity(replacement.version)
            .context("Missing source installation");
    }
    if input.transition == ActivationTransition::Resume {
        return existing
            .filter(|_| {
                !catalog.active_release(
                    input.capability_id,
                    input.version,
                    current,
                )
            })
            .and_then(|row| row.identity(input.version))
            .context("No retained installation");
    }
    if let Some(row) = existing.filter(|row| row.active) {
        return row
            .identity(input.version)
            .context("Missing active installation");
    }
    Ok(InstallationIdentity {
        id: revision,
        version: input.version.to_owned(),
    })
}

fn select_installation(
    approval: &ApprovedRelease,
    existing: Option<&CapabilityActivation>,
    input: Option<&str>,
) -> Result<Option<InstallationValues>> {
    let provided = input.map(InstallationValues::parse).transpose()?;
    let Some(schema) = &approval.installation else {
        ensure!(
            provided.as_ref().is_none_or(InstallationValues::is_empty),
            "Release has no installation schema"
        );
        return Ok(None);
    };
    let values = provided
        .or_else(|| {
            existing.and_then(|activation| activation.installation.clone())
        })
        .unwrap_or_default();
    schema.verify_values(&values)?;
    Ok(Some(values))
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
