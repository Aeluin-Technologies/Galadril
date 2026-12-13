//! Persistence of admitted, validated GOL instances. A stored revision grants
//! no authority to read a field, follow a reference or open a Library file.

use std::collections::BTreeMap;

use anyhow::Result;
use galadril_ontology::instance::{DefinitionPin, Instance, Validated};
use serde_json::Value;

/// Private namespace derived from the principal and the active installation.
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
    pub fields: BTreeMap<String, Value>,
    pub related_to: Option<String>,
    pub document_id: Option<String>,
    pub after: Option<String>,
    pub limit: u16,
}

/// A replacement of revision N-1 by N, or creation at revision one.
/// The validated references and key must come from the pinned GOL validator.
pub struct InstanceCommit {
    pub instance: Instance,
    pub request_id: String,
    pub validated: Validated,
    pub migrate_from: Option<DefinitionPin>,
}

/// Re-admit at the commit boundary, including retries. Implementations must
/// not try to write the same record or wait indefinitely for shared resources.
#[async_trait::async_trait]
pub trait CommitGuard: Send + Sync {
    /// The locked head before this write, or the current head on replay.
    async fn recheck(&self, previous: Option<&Instance>) -> Result<()>;
}

/// Transactional store. Reads return internal candidates for fresh admission.
#[async_trait::async_trait]
pub trait InstanceStore: Send + Sync {
    async fn get(
        &self,
        scope: &InstanceScope,
        id: &str,
    ) -> Result<Option<Instance>>;

    async fn search(
        &self,
        scope: &InstanceScope,
        query: &InstanceQuery,
    ) -> Result<Vec<Instance>>;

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
