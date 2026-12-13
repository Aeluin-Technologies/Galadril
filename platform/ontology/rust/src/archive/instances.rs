//! Trusted storage codec for immutable instance revisions and snapshots.
//!
//! PostgreSQL owns the committed data, its scope and the publication pin.
//! Only archive already checked revisions. A snapshot must come from one
//! consistent database read. Integrity checking here grants no disclosure,
//! replay or migration rights. The host must authorize each use against live
//! instance, member, endpoint, installation and publication authority.

use golc_wire::Kind;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::builder::Writer;
use super::container::{Content, digest};
use super::reader::{Index, payload};
use super::{ArchiveError, ArchivePin, RangeReader, decode, encode};
use crate::instance::{DefinitionPin, Instance, valid_instance_id};

const MANIFEST: &str = "instance-manifest";
const MAX_ROWS: usize = 4096;
const MAX_ARCHIVE: usize = 64 * 1024 * 1024;

/// Complete storage namespace selected by the trusted host.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveScope {
    /// Verified tenant identity.
    pub tenant: String,
    /// Host-selected workspace.
    pub workspace: String,
    /// Exact installation.
    pub installation: String,
    /// Resource owner, also the actor on each committed revision.
    pub owner_id: String,
    /// Admitted capability within the installation.
    pub capability_id: String,
}

impl ArchiveScope {
    fn valid(&self) -> bool {
        [
            &self.tenant,
            &self.workspace,
            &self.installation,
            &self.owner_id,
            &self.capability_id,
        ]
        .iter()
        .all(|id| id.len() <= 512 && !id.trim().is_empty())
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    scope: ArchiveScope,
    ontology_id: String,
    module_version: String,
    source_revision: String,
    generation: String,
    sha256: String,
}

impl Manifest {
    fn new(scope: &ArchiveScope, pin: &DefinitionPin) -> Self {
        Self {
            scope: scope.clone(),
            ontology_id: pin.ontology_id.clone(),
            module_version: pin.module_version.clone(),
            source_revision: pin.source_revision.clone(),
            generation: pin.generation.clone(),
            sha256: pin.sha256.clone(),
        }
    }

    fn accepts(&self, item: &Instance) -> bool {
        let pin = &item.definition;
        self.scope.tenant == item.tenant_id &&
            self.scope.owner_id == item.actor_id &&
            self.scope.workspace == item.workspace_id &&
            self.scope.installation == item.installation_id &&
            self.ontology_id == pin.ontology_id &&
            self.module_version == pin.module_version &&
            self.source_revision == pin.source_revision &&
            self.generation == pin.generation &&
            self.sha256 == pin.sha256 &&
            pin.target().is_ok() &&
            matches!(item.state.as_str(), "active" | "retired")
    }
}

// Directory cache entries never contain cleartext instance names or values.
fn key(id: &str, revision: u64) -> Result<String, ArchiveError> {
    if !valid_instance_id(id) || revision == 0 {
        return Err(ArchiveError::Invalid);
    }
    let digest = Sha256::new()
        .chain_update(id.as_bytes())
        .chain_update(revision.to_be_bytes())
        .finalize();
    Ok(format!("i/{digest:x}"))
}

// PostgreSQL JSONB and serde_json's preserve_order feature can produce
// different object orders for the same revision during replay.
fn encode_row(row: &Instance) -> Result<Vec<u8>, ArchiveError> {
    if row
        .body
        .fields
        .values()
        .all(|value| !value.is_object() && !value.is_array())
    {
        return encode(row);
    }
    let mut canonical = row.clone();
    for value in canonical.body.fields.values_mut() {
        value.sort_all_objects();
    }
    encode(&canonical)
}

/// One immutable GOLC derivative ready for verified publication.
pub struct InstanceArchive {
    bytes: Vec<u8>,
    pin: ArchivePin,
}

impl InstanceArchive {
    /// Serializes one committed revision without invoking the compiler.
    ///
    /// # Errors
    ///
    /// Rejects invalid identities, scope or pin and excessive block sizes.
    pub fn revision(
        scope: &ArchiveScope,
        item: &Instance,
    ) -> Result<Self, ArchiveError> {
        Self::build(scope, std::slice::from_ref(item), Content::Revision)
    }

    /// Serializes one revision per identity for a single compiled generation.
    /// Input order is immaterial. Multiple entities and relations may coexist.
    ///
    /// # Errors
    ///
    /// Rejects empty or oversized snapshots, duplicate identities, scope or
    /// generation drift and malformed revision metadata.
    pub fn snapshot(
        scope: &ArchiveScope,
        items: &[Instance],
    ) -> Result<Self, ArchiveError> {
        Self::build(scope, items, Content::Snapshot)
    }

    fn build(
        scope: &ArchiveScope,
        items: &[Instance],
        content: Content,
    ) -> Result<Self, ArchiveError> {
        if !scope.valid() || items.len() > MAX_ROWS {
            return Err(ArchiveError::Encoding);
        }
        let first = items.first().ok_or(ArchiveError::Encoding)?;
        let manifest = Manifest::new(scope, &first.definition);
        let mut rows: Vec<_> = items.iter().collect();
        rows.sort_unstable_by_key(|row| row.instance_id.as_str());
        let mut writer = Writer::new();
        writer.add(Kind::Module, MANIFEST.into(), &encode(&manifest)?)?;
        let mut previous = None;
        for row in rows {
            if !manifest.accepts(row) || previous == Some(&row.instance_id) {
                return Err(ArchiveError::Encoding);
            }
            previous = Some(&row.instance_id);
            writer.add(
                Kind::Definition,
                key(&row.instance_id, row.revision)?,
                &encode_row(row)?,
            )?;
            if writer.len() > MAX_ARCHIVE {
                return Err(ArchiveError::Encoding);
            }
        }
        let (bytes, pin) = writer.finish(content)?;
        if bytes.len() > MAX_ARCHIVE {
            return Err(ArchiveError::Encoding);
        }
        Ok(Self { bytes, pin })
    }

    /// Complete artifact for immutable object storage.
    #[must_use]
    pub fn bytes(&self) -> &[u8] {
        &self.bytes
    }

    /// Trusted header digest to retain independently of object storage.
    #[must_use]
    pub fn pin(&self) -> ArchivePin {
        self.pin
    }

    /// Complete object digest for upload checks and recovery.
    #[must_use]
    pub fn sha256(&self) -> [u8; 32] {
        digest(&self.bytes)
    }
}

/// Storage-side sparse reader. Only verified directory pages are cached.
pub struct InstanceReader<R> {
    index: Index<R>,
    manifest: Manifest,
    content: Content,
}

impl<R: RangeReader> InstanceReader<R> {
    /// Opens a host-selected publication and verifies its manifest.
    ///
    /// # Errors
    ///
    /// Rejects definition archives, mismatched pins or scope, corrupt data,
    /// oversized input and range I/O failures.
    pub async fn open(
        source: R,
        pin: ArchivePin,
        scope: &ArchiveScope,
    ) -> Result<Self, ArchiveError> {
        if !scope.valid() || source.length()? > MAX_ARCHIVE as u64 {
            return Err(ArchiveError::Invalid);
        }
        let (index, content) = Index::open(source, pin, false).await?;
        if content == Content::Definitions {
            return Err(ArchiveError::Version);
        }
        let manifest = index
            .record(MANIFEST, Kind::Module, |block| {
                decode::<Manifest>(payload(block)?)
            })
            .await?
            .filter(|manifest| manifest.scope == *scope)
            .ok_or(ArchiveError::Invalid)?;
        Ok(Self {
            index,
            manifest,
            content,
        })
    }

    /// Whether this publication represents a consistent snapshot.
    #[must_use]
    pub fn is_snapshot(&self) -> bool {
        self.content == Content::Snapshot
    }

    /// Reads an exact historical row inside the trusted storage boundary.
    /// Before use, compare the result with current authority and pinning.
    ///
    /// # Errors
    ///
    /// Rejects an absent row, corrupt range, wrong identity, revision,
    /// generation or scope. Do not expose storage errors to plugin callers.
    pub async fn read(
        &self,
        id: &str,
        revision: u64,
    ) -> Result<Instance, ArchiveError> {
        self.index
            .record(&key(id, revision)?, Kind::Definition, |block| {
                decode::<Instance>(payload(block)?)
            })
            .await?
            .filter(|item| {
                item.instance_id == id &&
                    item.revision == revision &&
                    self.manifest.accepts(item)
            })
            .ok_or(ArchiveError::Invalid)
    }
}
