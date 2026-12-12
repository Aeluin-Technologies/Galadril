//! Tenant activation and immutable release resolution.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use uuid::Uuid;

use crate::application::ports::revision::RevisionStore;
use crate::application::registry::Registry;
use crate::domain::activation::{
    ActivationBinding, CapabilityActivation, CapabilityResolution,
};
use crate::domain::capabilities::{
    valid_capability_id, valid_capability_version,
};
use crate::domain::identity::valid_tenant;

const MAX_ACTIVATIONS: usize = 1024;
const MAX_PAGE: u32 = 100;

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
