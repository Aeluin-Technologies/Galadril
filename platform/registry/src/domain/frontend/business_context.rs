//! Approved context bounds. The installed generation owns GOL semantics.

use std::collections::BTreeSet;

use anyhow::{Result, ensure};
use galadril_ontology::{Name, OntologyId};
use serde::{Deserialize, Serialize};

use super::vocabulary::unique_identifiers;
use crate::domain::capabilities::valid_capability_id;

/// A release may request a bounded subset of a published ontology.
/// The host still resolves each symbol and authorizes each operation.
#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct BusinessContext {
    /// Version of this declaration, independent of the GOL module version.
    pub version: u8,
    /// Qualified primary ontology of the package.
    pub ontology_id: String,
    /// Local entity names eligible as context roots.
    pub roots: Vec<String>,
    /// Local relation names eligible for traversal.
    #[serde(default)]
    pub relations: Vec<String>,
    /// Whether authorized document links may participate.
    pub documents: bool,
    /// Maximum number of nodes in one projection, including the root.
    pub max_nodes: u8,
    /// Only logical slots and intended uses may appear in the descriptor.
    #[serde(default)]
    pub vault: Vec<VaultRequirement>,
}

impl BusinessContext {
    pub(super) fn validate(&self) -> Result<()> {
        ensure!(
            self.version == 1 &&
                valid_capability_id(&self.ontology_id) &&
                self.ontology_id.parse::<OntologyId>().is_ok() &&
                (1..=64).contains(&self.max_nodes) &&
                (1..=64).contains(&self.roots.len()) &&
                self.relations.len() <= 64,
            "Invalid business context identity or bounds"
        );
        let mut symbols = BTreeSet::new();
        for symbol in self.roots.iter().chain(&self.relations) {
            ensure!(
                symbol.len() <= 128 &&
                    symbol.parse::<Name>().is_ok() &&
                    symbols.insert(symbol.as_str()),
                "Invalid or ambiguous business context symbol"
            );
        }
        ensure!(
            self.vault.len() <= 32 &&
                unique_identifiers(
                    self.vault.iter().map(|slot| slot.slot.as_str())
                ) &&
                self.vault.iter().all(VaultRequirement::valid),
            "Invalid vault requirements"
        );
        Ok(())
    }
}

/// Metadata about a named slot. Secret values never travel in this contract.
#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct VaultRequirement {
    /// Identifier local to the release.
    pub slot: String,
    /// Sensitivity category for policy selection.
    pub kind: VaultKind,
    /// Requested purposes, each requiring an independent decision.
    pub purposes: Vec<VaultPurpose>,
    /// Upper bound on retention, in days.
    #[serde(default = "default_retention_days")]
    pub retention_days: u16,
}

const fn default_retention_days() -> u16 {
    30
}

impl VaultRequirement {
    fn valid(&self) -> bool {
        let mut purposes = BTreeSet::new();
        (1..=365).contains(&self.retention_days) &&
            !self.purposes.is_empty() &&
            self.purposes.iter().all(|purpose| purposes.insert(purpose))
    }
}

/// Categories of restricted material a plugin may reference.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum VaultKind {
    /// Confidential service material.
    Secret,
    /// Authentication material.
    Credential,
    /// Private owner data.
    Private,
    /// Information subject to limited disclosure.
    Restricted,
}

/// Requested operations are independent. In particular service use does
/// not imply read, export or model access.
#[derive(
    Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Deserialize, Serialize,
)]
#[serde(rename_all = "snake_case")]
pub enum VaultPurpose {
    /// Enroll a new value.
    Create,
    /// Replace an existing value.
    Update,
    /// Reveal to an authorized human.
    HumanRead,
    /// Use within an approved service boundary.
    ServiceUse,
    /// Resolve at final document rendering.
    DocumentInject,
    /// Include in an approved export.
    Export,
    /// Send to an approved recipient.
    Transmit,
    /// Include in an approved model invocation.
    Model,
    /// Withdraw a reference.
    Revoke,
    /// Erase retained material.
    Delete,
    /// Re-encrypt under a different host key.
    Rotate,
}
