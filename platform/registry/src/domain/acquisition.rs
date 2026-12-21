//! Tenant-owned acquisition sources. Only opaque operator profile handles
//! cross this boundary. A publication is one immutable tenant commit.

mod lifecycle;

use anyhow::{Result, ensure};
pub(crate) use lifecycle::SourceError;
use serde::{Deserialize, Serialize};

use super::identity::{valid_revision, valid_tenant};
use super::ingestion::{PublishedIngestion, valid_media_type};
use super::models::name;
use super::state::GolBindingRecord;

/// Declarative producer and its exact ingestion destination.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SourceSpec {
    /// Installed, approved connector identity.
    pub connector: String,
    /// Exact connector catalog release.
    pub catalog_version: String,
    /// Tenant-scoped reference to an operator connection profile.
    pub connection: String,
    /// Opaque selection within the approved connection.
    pub selection: String,
    /// Minimum interval between acquisitions in seconds.
    pub interval_seconds: u32,
    /// Authorized upload group.
    pub group: String,
    /// Published root pipeline.
    pub pipeline_id: String,
    /// Immutable deployment commit.
    pub revision_id: String,
    /// Producer in that pipeline, distinct from the acquisition identity.
    pub source_id: String,
    /// Bound GOL package.
    pub ontology_id: String,
    /// Qualified GOL symbol.
    pub symbol_key: String,
    /// Single portable object name without path components.
    pub file_name: String,
    /// Expected media type, independently inspected on delivery.
    pub media_type: String,
    /// Operator-defined sensitivity tier.
    pub classification: String,
    /// Logical processing purpose.
    pub purpose: String,
    /// Requested maximum retention in days.
    pub retention_days: u32,
}

pub(super) fn slug(value: &str) -> bool {
    value.len() <= 63 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() ||
                byte.is_ascii_digit() ||
                matches!(byte, b'_' | b'-')
        })
}

impl SourceSpec {
    pub(crate) fn verify_route(
        &self,
        tenant: &str,
        mut route: PublishedIngestion,
        binding: &GolBindingRecord,
    ) -> Result<()> {
        if route.contract.symbol_key.is_empty() &&
            let [symbol] = binding.symbols.as_slice()
        {
            route.contract.ontology_id.clone_from(&binding.ontology_id);
            route.contract.symbol_key.clone_from(symbol);
        }
        let key = format!(
            "{tenant}/raw/{}/00000000000000000000000000000000/{}",
            self.group, self.file_name
        );
        ensure!(
            route.pipeline_id == self.pipeline_id &&
                route.revision_id == self.revision_id &&
                route.source_id == self.source_id &&
                !route.is_secondary() &&
                binding.ontology_id == self.ontology_id &&
                binding.symbols.contains(&self.symbol_key) &&
                route.contract.ontology_id == self.ontology_id &&
                route.contract.symbol_key == self.symbol_key &&
                route.accepts(&key, &self.media_type, 1),
            "Source does not match ingestion contract"
        );
        Ok(())
    }

    /// Check syntax before any policy lookup or publication.
    ///
    /// # Errors
    /// Rejects unbounded values, executable expressions and invalid pins.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            slug(&self.connector) &&
                name(&self.catalog_version) &&
                self.catalog_version.len() <= 64 &&
                slug(&self.connection) &&
                slug(&self.selection),
            "Invalid source profile"
        );
        ensure!(
            (1..=86400).contains(&self.interval_seconds) &&
                (1..=3650).contains(&self.retention_days) &&
                slug(&self.purpose) &&
                matches!(
                    self.classification.as_str(),
                    "public" | "internal" | "restricted"
                ),
            "Invalid source policy"
        );
        ensure!(
            valid_tenant(&self.group) &&
                name(&self.pipeline_id) &&
                valid_revision(&self.revision_id) &&
                name(&self.source_id) &&
                name(&self.ontology_id) &&
                self.symbol_key
                    .split_once("::")
                    .is_some_and(|(owner, symbol)| owner ==
                        self.ontology_id &&
                        name(symbol)),
            "Invalid source publication"
        );
        ensure!(
            name(&self.file_name) &&
                !self.file_name.contains("..") &&
                !self.file_name.ends_with('.') &&
                valid_media_type(&self.media_type),
            "Invalid source object"
        );
        Ok(())
    }
}

/// Desired state, independent of any worker's live health.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SourceState {
    /// Awaiting validation.
    Draft,
    /// Validated but inactive.
    Validated,
    /// Eligible for a lease after independent admission.
    Active,
    /// Temporarily ineligible for a lease.
    Suspended,
    /// Permanently ineligible for a lease.
    Revoked,
    /// Tombstone fencing identity reuse.
    Deleted,
}

/// Tenant-local source generation persisted at the returned revision.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    /// Stable source identity.
    pub id: String,
    /// Strictly increasing generation fencing obsolete workers.
    pub version: u64,
    /// Authenticated principal who last replaced the specification.
    pub owner: String,
    /// Desired lifecycle state.
    pub state: SourceState,
    /// Immutable configuration for this generation.
    pub spec: SourceSpec,
}

/// One command applied under a tenant revision fence.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SourceAction {
    /// Reserve a fresh identity.
    Create,
    /// Replace the inactive specification and invalidate validation.
    Update,
    /// Verify the draft against the live deployment.
    Validate,
    /// Recheck the deployment before scheduling.
    Activate,
    /// Stop scheduling and fence outstanding leases.
    Suspend,
    /// Permanently retire a source.
    Revoke,
    /// Keep a tombstone for a retired identity.
    Delete,
}

/// Untrusted command. Neither ownership nor generation is caller-selected.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SourceChange {
    /// Tenant-local acquisition identity.
    pub id: String,
    /// Requested transition.
    pub action: SourceAction,
    /// Required exactly for creation and replacement.
    pub spec: Option<SourceSpec>,
}

/// Consistent projection from one tenant commit.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Sources {
    /// Tenant head for the next compare-and-swap.
    pub revision: String,
    /// Generations ordered by identity, including terminal tombstones.
    pub items: Vec<Source>,
}

#[cfg(test)]
#[path = "../../tests/unit/acquisition.rs"]
mod tests;
