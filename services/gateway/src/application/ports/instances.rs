//! Persistence of admitted, validated GOL instances. A stored revision grants
//! no authority to read a field, follow a reference or open a Library file.

use std::collections::BTreeMap;

use anyhow::Result;
use galadril_ontology::instance::{DefinitionPin, Instance, Validated};
use serde_json::Value;

/// Personal or explicitly authorized project namespace derived from the
/// principal and the active installation.
#[derive(Clone, Eq, PartialEq)]
pub struct InstanceScope {
    pub tenant_id: String,
    pub owner_id: String,
    pub workspace_id: String,
    pub capability_id: String,
    pub installation_id: String,
}

/// Conjunctive equality query on current active instances, ordered by ID.
/// `related_to` finds sources of a direct GOL reference to a target.
#[derive(Default)]
pub struct InstanceQuery {
    pub symbol: String,
    pub instance_id: Option<String>,
    pub fields: BTreeMap<String, Value>,
    pub related_to: Option<String>,
    pub document_id: Option<String>,
    pub after: Option<String>,
    pub limit: u16,
}

/// Host selection for a new qualification of one existing document.
#[derive(serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub struct DocumentImport {
    pub capability_id: String,
    pub version: String,
    pub revision: String,
    pub instance_id: String,
    pub expected_revision: u64,
    pub definition: DefinitionPin,
}

/// Only Gateway may resolve the durable installation for the source.
#[derive(serde::Serialize)]
pub struct ImportReceipt {
    pub selection: DocumentImport,
    pub installation_id: String,
}

/// A replacement of revision N-1 by N, or creation at revision one.
/// The validated references and key must come from the pinned GOL validator.
pub struct InstanceCommit {
    /// Verified principal, independent of the namespace used for storage.
    pub writer_id: String,
    pub instance: Instance,
    pub request_id: String,
    pub validated: Validated,
    pub migrate_from: Option<DefinitionPin>,
    /// Immutable import provenance participates in replay equality.
    pub document_import: Option<ImportReceipt>,
}

/// Re-admit at the commit boundary, including retries. Implementations must
/// not try to write the same record or wait indefinitely for shared resources.
#[async_trait::async_trait]
pub trait CommitGuard: Send + Sync {
    /// The locked head before this write, or the current head on replay.
    async fn recheck(&self, previous: Option<&Instance>) -> Result<()>;
}

/// The use case binds the independently authenticated checkpoint to
/// its role in the active instance history.
pub enum ProjectionRecovery {
    /// Recover the current answer only at the settled publication frontier.
    Current([u8; 32]),
    /// Verify the prior cut as input to a correction. The historical
    /// result cannot be released as the current answer.
    Predecessor([u8; 32]),
}

/// Private, host-admitted projection. The principal is independent of the
/// owner. A supplied anchor requires exact recovery, never recreation.
pub struct Projection<'a> {
    pub scope: &'a InstanceScope,
    pub principal: &'a str,
    pub channel: (&'static str, &'static str),
    pub current: &'a Instance,
    pub authority: [u8; 32],
    pub predecessor: [u8; 32],
    pub recover: Option<ProjectionRecovery>,
    pub state: std::sync::Arc<eskg_gol::maintenance::State>,
}

/// Authenticated attribution kept in the ledger, outside the mutable body.
/// In project workspaces the writer can differ from the stable namespace
/// owner.
pub struct Origin {
    pub writer: String,
    pub request: String,
}

/// Transactional store. Reads return internal candidates for fresh admission.
#[async_trait::async_trait]
pub trait InstanceStore: Send + Sync {
    /// Resolve the writer and request of this exact, previously admitted row.
    async fn origin(
        &self,
        _scope: &InstanceScope,
        _row: &Instance,
    ) -> Result<Origin> {
        anyhow::bail!("Origin unavailable")
    }

    /// Confirm the exact certified cut under live historical and present
    /// rights. No adapter may substitute a missing proof with an empty
    /// result.
    async fn publish_knowledge(
        &self,
        _projection: Projection<'_>,
        _access: &dyn CommitGuard,
    ) -> Result<[u8; 32]> {
        anyhow::bail!("Knowledge persistence unavailable")
    }

    async fn get(
        &self,
        scope: &InstanceScope,
        id: &str,
    ) -> Result<Option<Instance>>;

    /// Internal evidence for a bounded, inclusive range in ascending order.
    /// Missing and unauthorized rows never justify negative conclusions.
    /// Callers must verify continuity and reauthorize the entire sequence.
    async fn revisions(
        &self,
        scope: &InstanceScope,
        id: &str,
        first: u64,
        last: u64,
    ) -> Result<Vec<Instance>>;

    async fn search(
        &self,
        scope: &InstanceScope,
        query: &InstanceQuery,
    ) -> Result<Vec<Instance>>;

    /// Advance all linked heads or none. Check every locked predecessor
    /// under the same authorization guard, including exact replays.
    async fn migrate(
        &self,
        scope: &InstanceScope,
        commands: &[InstanceCommit],
        guard: &dyn CommitGuard,
    ) -> Result<()>;

    /// Commit references, business key and archive work atomically. Reusing
    /// a request ID for different input is a conflict.
    async fn commit(
        &self,
        scope: &InstanceScope,
        command: &InstanceCommit,
        guard: &dyn CommitGuard,
    ) -> Result<Instance>;
}

/// Reload the authorized revision before retrying an incompatible mutation.
#[derive(Debug)]
pub struct Conflict;

impl std::fmt::Display for Conflict {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str("Instance revision conflict")
    }
}

impl std::error::Error for Conflict {}
