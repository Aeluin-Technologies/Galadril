//! Approved context bounds. The installed generation owns GOL semantics.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Result, ensure};
use galadril_ontology::{Name, OntologyId};
use serde::{Deserialize, Serialize};

use super::vocabulary::unique_identifiers;
use crate::domain::capabilities::{
    valid_capability_id, valid_capability_version,
};

/// Reviewed compatibility between two declarations, never data authority.
#[derive(
    Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize, Deserialize,
)]
#[serde(deny_unknown_fields)]
pub struct DocumentImportRule {
    /// Source capability and exact approved release.
    pub capability_id: String,
    /// Source capability version.
    pub version: String,
    /// Source entity with a Library attachment.
    pub symbol: String,
    /// Destination entity in this declaration.
    pub target: String,
    /// Optional source field whose asserted SHA-256 must match the Library
    /// file.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_digest_field: Option<String>,
}

/// A single proposition approved for explicit, per-generation model transfer.
/// The host resolves the named program against the current ontology.
#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ModelQuestion {
    /// Eligible root entity.
    pub root: String,
    /// Consent label distinct from scalar fields.
    pub name: String,
    /// Installed GOL program.
    pub program: String,
    /// Ground predicate.
    pub predicate: String,
    /// Ordered constants, including deliberate repetitions.
    pub arguments: Vec<String>,
}

impl ModelQuestion {
    fn valid(&self) -> bool {
        (1..=8).contains(&self.arguments.len()) &&
            [&self.name, &self.program, &self.predicate]
                .into_iter()
                .chain(&self.arguments)
                .all(|item| {
                    item.len() <= 64 && item.parse::<Name>().is_ok()
                })
    }
}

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
    /// Optional, version-pinned incoming document qualifications.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub document_imports: Vec<DocumentImportRule>,
    /// Reviewed non-secret scalar fields eligible for a single explicit user
    /// selection.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub model_fields: BTreeMap<String, Vec<String>>,
    /// Only the status of an explicitly selected proposition may be
    /// transferred.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub model_questions: Vec<ModelQuestion>,
    /// Maximum number of nodes in one projection, including the root.
    pub max_nodes: u8,
    /// Only logical slots and intended uses may appear in the descriptor.
    #[serde(default)]
    pub vault: Vec<VaultRequirement>,
}

impl BusinessContext {
    fn eligible_field(&self, field: &str) -> bool {
        let name = field.replace('_', "").to_ascii_lowercase();
        !self
            .vault
            .iter()
            .any(|entry| entry.slot.eq_ignore_ascii_case(field)) &&
            ![
                "actor",
                "tenant",
                "owner",
                "workspace",
                "installation",
                "principal",
                "credential",
                "token",
                "password",
                "passphrase",
                "secret",
                "vault",
                "apikey",
                "privatekey",
            ]
            .iter()
            .any(|part| name.contains(*part)) &&
            !matches!(
                name.as_str(),
                "id" | "userid" | "documentid" | "fileid"
            )
    }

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
        for (root, fields) in &self.model_fields {
            let mut seen = BTreeSet::new();
            ensure!(
                self.roots.contains(root) &&
                    (1..=16).contains(&fields.len()) &&
                    fields.iter().all(|field| {
                        field.len() <= 128 &&
                            field.parse::<Name>().is_ok() &&
                            seen.insert(field) &&
                            self.eligible_field(field)
                    }),
                "Invalid model field declaration"
            );
        }
        let mut questions = BTreeSet::new();
        ensure!(
            self.model_questions.len() <= 16 &&
                self.model_questions.iter().all(|q| {
                    self.roots.contains(&q.root) &&
                        q.valid() &&
                        self.eligible_field(&q.name) &&
                        !self
                            .model_fields
                            .get(&q.root)
                            .is_some_and(|fields| fields.contains(&q.name)) &&
                        questions.insert((&q.root, &q.name))
                }),
            "Invalid model question declaration"
        );
        let mut imports = BTreeSet::new();
        ensure!(
            self.document_imports.len() <= 16 &&
                self.document_imports.iter().all(|rule| {
                    self.documents &&
                        valid_capability_id(&rule.capability_id) &&
                        valid_capability_version(&rule.version) &&
                        rule.symbol.len() <= 128 &&
                        rule.symbol.parse::<Name>().is_ok() &&
                        self.roots.contains(&rule.target) &&
                        rule.source_digest_field.as_ref().is_none_or(
                            |field| {
                                field.len() <= 128 &&
                                    field.parse::<Name>().is_ok()
                            },
                        ) &&
                        imports.insert((
                            &rule.capability_id,
                            &rule.version,
                            &rule.symbol,
                            &rule.target,
                        ))
                }),
            "Invalid document imports"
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
