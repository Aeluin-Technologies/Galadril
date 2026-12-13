//! Identity, definition provenance and immutable values at a revision.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::validation::Error;
use crate::{ModuleVersion, SymbolRef};

/// Exact definition identity supplied by a trusted publication resolver.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DefinitionPin {
    /// Qualified module identity.
    pub ontology_id: String,
    /// Exact semantic version.
    pub module_version: String,
    /// Immutable source commit.
    pub source_revision: String,
    /// Active publication identity as 32 lowercase hex digits.
    pub generation: String,
    /// Lowercase hex SHA-256 pin of the authenticated GOLC header.
    pub sha256: String,
    /// Local declaration name.
    pub symbol: String,
    /// Either `entity` or `relation`.
    pub kind: String,
}

impl DefinitionPin {
    /// Parses the logical identity and checks the physical pin's format.
    ///
    /// # Errors
    ///
    /// Returns a metadata-safe error for malformed or noncanonical pins.
    /// The host must also verify the pin against the trusted live manifest.
    pub fn target(&self) -> Result<SymbolRef, Error> {
        if !matches!(self.kind.as_str(), "entity" | "relation") ||
            !hex(&self.sha256, 64) ||
            !hex(&self.generation, 32) ||
            !(1..=256).contains(&self.source_revision.len()) ||
            !self.source_revision.bytes().all(|b| {
                b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-')
            })
        {
            return Err(Error::Invalid);
        }
        let module = ModuleVersion::new(
            self.ontology_id.parse().map_err(|_| Error::Invalid)?,
            self.module_version.parse().map_err(|_| Error::Invalid)?,
        );
        Ok(module.reference(self.symbol.parse().map_err(|_| Error::Invalid)?))
    }

    /// Checks logical identity and category against the authorized symbol.
    ///
    /// # Errors
    ///
    /// Rejects malformed pins, fields, other categories and version drift.
    #[cfg(feature = "export")]
    pub fn check(
        &self,
        description: &crate::export::SymbolDescription,
    ) -> Result<(), Error> {
        if description.target != crate::Reference::Symbol(self.target()?) ||
            !matches!(
                (self.kind.as_str(), description.kind),
                ("entity", crate::SymbolKind::Entity) |
                    ("relation", crate::SymbolKind::Relation)
            )
        {
            return Err(Error::Invalid);
        }
        Ok(())
    }
}

/// Evidence claimed for one supplied field by the actor of this revision.
/// Neither an assertion nor its source document grants traversal authority.
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Assertion {
    /// Name of the asserted value.
    pub field: String,
    /// One attached Library document.
    pub document: String,
}

/// Full replacement proposal. Omitted maps and collections are empty.
#[derive(Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct InstanceBody {
    /// Canonical GOL values. Integers use exact decimal strings.
    pub fields: BTreeMap<String, Value>,
    /// Relation participants grouped by declared role.
    pub roles: BTreeMap<String, Vec<String>>,
    /// References to Library resources, without copies of document bytes.
    pub documents: Vec<String>,
    /// Field provenance within this revision.
    pub assertions: Vec<Assertion>,
}

/// One immutable revision. The trusted host supplies scope and actor.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Instance {
    /// Verified tenant.
    pub tenant_id: String,
    /// Host-selected workspace.
    pub workspace_id: String,
    /// Exact installation within that workspace.
    pub installation_id: String,
    /// Canonical lowercase hyphenated UUID.
    pub instance_id: String,
    /// One-based revision, incremented on every replacement.
    pub revision: u64,
    /// Compiled definition that governed this revision.
    pub definition: DefinitionPin,
    /// Host-bound namespace principal. A shared project uses its stable
    /// project identifier and the host ledger retains the actual writer.
    pub actor_id: String,
    /// `active` or terminal `retired`.
    pub state: String,
    /// Values and links at this exact revision.
    pub body: InstanceBody,
}

/// A typed reference awaiting transactional and authorization checks.
#[derive(Clone, PartialEq, Eq)]
pub struct InstanceReference {
    /// Top-level field or role that owns the reference.
    pub member: String,
    /// Exact logical target within the same scope.
    pub instance_id: String,
    /// Required target entity and version.
    pub target: SymbolRef,
}

/// Index material derived from a checked proposal, never accepted on the wire.
#[derive(Clone, PartialEq, Eq)]
pub struct Validated {
    /// SHA-256 of the canonical composite key, if declared.
    pub business_key: Option<String>,
    /// References requiring live endpoint checks before commit.
    pub references: Vec<InstanceReference>,
}

fn hex(value: &str, size: usize) -> bool {
    value.len() == size &&
        value
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f'))
}

/// Whether an identity has the unique spelling accepted in instance links.
#[must_use]
pub fn valid_instance_id(id: &str) -> bool {
    id.len() == 36 &&
        id != "00000000-0000-0000-0000-000000000000" &&
        id.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_digit() || matches!(b, b'a'..=b'f')
            }
        })
}

/// Whether a document identity uses the canonical Library spelling.
#[must_use]
pub fn valid_document_id(id: &str) -> bool {
    hex(id, 32)
}
