//! Explicit operator approval by tenant. No wildcard or fallback approval.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Result, ensure};
use serde::Deserialize;

use super::EmbeddingProfile;
use crate::domain::identity::valid_tenant;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    version: u8,
    tenants: Vec<Approval>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approval {
    tenant_id: String,
    profiles: Vec<EmbeddingProfile>,
}

/// Profiles provisioned by a deployment operator separately from plugins.
#[derive(Default)]
pub struct EmbeddingCatalog(BTreeMap<String, Vec<EmbeddingProfile>>);

impl EmbeddingCatalog {
    /// Validates all approvals before admitting the first tenant.
    ///
    /// # Errors
    ///
    /// Rejects invalid contracts, unknown versions, duplicate tenants or
    /// spaces, and oversized manifests.
    pub fn parse(bytes: &[u8]) -> Result<Self> {
        ensure!(bytes.len() <= 1024 * 1024, "Oversized embedding catalog");
        let manifest: Manifest = serde_json::from_slice(bytes)
            .map_err(|_| anyhow::anyhow!("Invalid embedding catalog"))?;
        ensure!(
            manifest.version == 1 && manifest.tenants.len() <= 1024,
            "Unsupported embedding catalog"
        );
        let mut tenants = BTreeMap::new();
        for approval in manifest.tenants {
            ensure!(
                valid_tenant(&approval.tenant_id),
                "Invalid embedding tenant"
            );
            Self::validate_selection(&approval.profiles)?;
            ensure!(
                tenants
                    .insert(approval.tenant_id, approval.profiles)
                    .is_none(),
                "Duplicate embedding tenant"
            );
        }
        Ok(Self(tenants))
    }

    pub(crate) fn validate_selection(
        profiles: &[EmbeddingProfile],
    ) -> Result<()> {
        let mut spaces = BTreeSet::new();
        ensure!(
            profiles.len() <= 16 &&
                profiles
                    .iter()
                    .all(|profile| spaces.insert(profile.space_id())),
            "Invalid embedding selection"
        );
        Ok(())
    }

    /// The exact ordered selection. Unconfigured tenants have no encoders.
    pub fn for_tenant(&self, tenant: &str) -> &[EmbeddingProfile] {
        self.0.get(tenant).map_or(&[], Vec::as_slice)
    }
}
