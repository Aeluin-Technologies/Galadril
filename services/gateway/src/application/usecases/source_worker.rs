//! Lease one read per poll. A valid worker proof authenticates a workload,
//! never a source owner, a publication or an upload.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Weak};

use anyhow::{Context, Result, ensure};
use galadril_registry::domain::acquisition::{Source, SourceState};
use secrecy::zeroize::Zeroizing;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::authorization::QueryContext;
use super::sources::SourceService;
use super::uploads::{SourceGuard, UploadService};
use crate::application::ports::source_status::{Lease, SourceStatusStore};
use crate::domain::source_policy::Connection;
use crate::domain::upload::Session;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct Job {
    pub id: String,
    pub version: u64,
    pub connection: String,
    pub selection: String,
    pub driver: String,
    pub token: String,
    pub probe: bool,
    pub max_bytes: u32,
    pub family: &'static str,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Receipt {
    pub id: String,
    pub version: u64,
    pub token: String,
    pub outcome: String,
    pub identity: Option<String>,
}

#[async_trait::async_trait]
pub(crate) trait Capture: Send + Sync {
    /// Apply ordinary quarantine, inspection and publication checks.
    async fn capture(
        &self,
        tenant: &str,
        source: &Source,
        context: &QueryContext,
        observation: &str,
        bytes: Vec<u8>,
    ) -> Result<()>;
}

#[async_trait::async_trait]
impl Capture for UploadService {
    async fn capture(
        &self,
        tenant: &str,
        source: &Source,
        context: &QueryContext,
        observation: &str,
        bytes: Vec<u8>,
    ) -> Result<()> {
        UploadService::capture(
            self,
            tenant,
            source,
            context,
            observation,
            bytes,
        )
        .await
    }
}

/// Avoid retaining the authority through its own journal reader.
pub(crate) struct Guard(pub Weak<SourceService>);

fn matches_source(session: &Session, source: &Source, max_bytes: u32) -> bool {
    let spec = &source.spec;
    let file = &session.file;
    let route = &session.route;
    !session.extension &&
        source.state == SourceState::Active &&
        session.owner == source.owner &&
        session.group == spec.group &&
        session.issuer ==
            format!("acquisition:{}:{}", source.id, source.version) &&
        (1..=i64::from(max_bytes)).contains(&file.size) &&
        file.name == spec.file_name &&
        file.mime == spec.media_type &&
        file.metadata.is_empty() &&
        !route.attach_only &&
        file.pipeline_id.as_ref() == Some(&spec.pipeline_id) &&
        file.revision_id.as_ref() == Some(&spec.revision_id) &&
        file.source_id.as_ref() == Some(&spec.source_id) &&
        route.pipeline_id == spec.pipeline_id &&
        route.revision_id == spec.revision_id &&
        route.source_id == spec.source_id &&
        route.ontology_id == spec.ontology_id &&
        route.symbol_key == spec.symbol_key
}

#[async_trait::async_trait]
impl SourceGuard for Guard {
    async fn active(&self, session: &Session) -> Result<bool> {
        let sources =
            self.0.upgrade().context("Source authority unavailable")?;
        let current = sources.current(&session.tenant).await?;
        let Some(source) = current.items.iter().find(|source| {
            session.issuer ==
                format!("acquisition:{}:{}", source.id, source.version)
        }) else {
            return Ok(false);
        };
        let Ok(connection) =
            sources.policy().approve(&session.tenant, &source.spec)
        else {
            return Ok(false);
        };
        if !matches_source(session, source, connection.max_bytes) {
            return Ok(false);
        }
        sources.active(&session.tenant, source).await
    }
}

struct Worker {
    key: Zeroizing<[u8; 32]>,
    tenant: String,
    cursor: AtomicUsize,
}

/// Stateless authority over durable, generation-fenced leases. A worker
/// cannot choose its tenant or address a connection belonging to a peer.
pub(crate) struct Acquisition {
    sources: Arc<SourceService>,
    status: Arc<dyn SourceStatusStore>,
    uploads: Arc<dyn Capture>,
    workers: BTreeMap<String, Worker>,
}

impl Acquisition {
    /// # Errors
    /// Require exactly one unique key per isolated worker at startup.
    pub(crate) fn new(
        sources: Arc<SourceService>,
        status: Arc<dyn SourceStatusStore>,
        uploads: Arc<dyn Capture>,
        mut keys: BTreeMap<String, Zeroizing<[u8; 32]>>,
    ) -> Result<Self> {
        let mut workers = BTreeMap::new();
        let mut distinct = BTreeSet::new();
        for grant in &sources.policy().connections {
            if !workers.contains_key(&grant.worker) {
                let key = keys
                    .remove(&grant.worker)
                    .context("Missing worker key")?;
                ensure!(
                    key.iter().any(|&b| b != 0) &&
                        distinct.insert(Sha256::digest(*key)),
                    "Invalid worker key"
                );
                workers.insert(
                    grant.worker.clone(),
                    Worker {
                        key,
                        tenant: grant.tenant.clone(),
                        cursor: AtomicUsize::new(0),
                    },
                );
            }
        }
        ensure!(keys.is_empty(), "Unassigned worker key");
        Ok(Self {
            sources,
            status,
            uploads,
            workers,
        })
    }

    pub(crate) fn key(&self, worker: &str) -> Option<&[u8; 32]> {
        self.workers.get(worker).map(|w| &*w.key)
    }

    fn worker(&self, id: &str) -> Result<&Worker> {
        self.workers.get(id).context("Unknown worker")
    }

    /// # Errors
    /// Rejects replays across replicas, restarts and concurrent requests.
    pub(crate) async fn reserve_nonce(
        &self,
        worker: &str,
        nonce: &str,
    ) -> Result<()> {
        self.status
            .reserve_nonce(&self.worker(worker)?.tenant, worker, nonce)
            .await
    }

    fn assignment(
        &self,
        worker: &str,
        source: &Source,
    ) -> Result<&Connection> {
        let tenant = &self.worker(worker)?.tenant;
        let grant = self.sources.policy().approve(tenant, &source.spec)?;
        ensure!(grant.worker == worker, "Wrong acquisition worker");
        Ok(grant)
    }

    /// # Errors
    /// Fail closed on missing state. A worker only materializes a route
    /// once it holds a lease. An empty token retains an idle desired route.
    pub(crate) async fn poll(
        &self,
        worker: &str,
        replica: &str,
    ) -> Result<Vec<Job>> {
        let peer = self.worker(worker)?;
        let mut items = self.sources.current(&peer.tenant).await?.items;
        items.retain(|source| {
            matches!(
                source.state,
                SourceState::Active |
                    SourceState::Validated |
                    SourceState::Suspended
            ) && self.assignment(worker, source).is_ok()
        });
        ensure!(items.len() <= 32, "Acquisition quota exceeded");
        if !items.is_empty() {
            let start =
                peer.cursor.fetch_add(1, Ordering::Relaxed) % items.len();
            items.rotate_left(start);
        }
        let mut jobs = Vec::new();
        let mut busy = false;
        for source in items {
            let lease = if busy {
                None
            } else {
                let interval =
                    self.assignment(worker, &source)?.min_interval_seconds;
                self.status
                    .claim(&peer.tenant, &source, worker, replica, interval)
                    .await?
            };
            if lease.is_none() && source.state != SourceState::Active {
                continue;
            }
            if let Some(lease) = &lease {
                if self.sources.authorize(&peer.tenant, &source).await.is_err()
                {
                    self.deny(&source, worker, replica, lease).await?;
                    continue;
                }
                busy = true;
            }
            jobs.push(self.job(worker, &source, lease)?);
        }
        Ok(jobs)
    }

    async fn deny(
        &self,
        source: &Source,
        worker: &str,
        replica: &str,
        lease: &Lease,
    ) -> Result<()> {
        let tenant = &self.worker(worker)?.tenant;
        self.status
            .check(tenant, source, worker, replica, &lease.token)
            .await?;
        self.status
            .finish(tenant, source, worker, replica, &lease.token, "error")
            .await
    }

    fn job(
        &self,
        worker: &str,
        source: &Source,
        lease: Option<Lease>,
    ) -> Result<Job> {
        let grant = self.assignment(worker, source)?;
        let reader = self.sources.policy().reader(&grant.connector)?;
        let probe = lease.as_ref().is_some_and(|l| l.probe);
        ensure!(
            probe == (source.state != SourceState::Active),
            "Invalid probe"
        );
        Ok(Job {
            id: source.id.clone(),
            version: source.version,
            connection: grant.id.clone(),
            selection: source.spec.selection.clone(),
            driver: if reader.family == "plugin" {
                "plugin".into()
            } else {
                reader.id.clone()
            },
            token: lease.map_or_else(String::new, |l| l.token),
            probe,
            max_bytes: grant.max_bytes,
            family: reader.family,
        })
    }

    /// # Errors
    /// Reject expired, replayed and revoked assignments before staging. The
    /// upload service independently rechecks source authorization for every
    /// promotion and read, including recovery after an uncertain settlement.
    pub(crate) async fn finish(
        &self,
        worker: &str,
        replica: &str,
        receipt: Receipt,
        bytes: Vec<u8>,
    ) -> Result<()> {
        let tenant = &self.worker(worker)?.tenant;
        let snapshot = self.sources.current(tenant).await?;
        let source = snapshot
            .items
            .iter()
            .find(|s| s.id == receipt.id && s.version == receipt.version)
            .context("Stale source receipt")?;
        let grant = self.assignment(worker, source)?;
        let observation =
            receipt.observation(source, grant.max_bytes, &bytes)?;
        let lease = self
            .status
            .check(tenant, source, worker, replica, &receipt.token)
            .await?;
        ensure!(
            lease.probe == (source.state != SourceState::Active),
            "Stale lease"
        );
        let context = self.sources.authorize(tenant, source).await?;
        let captured = if let Some(identity) = observation {
            self.uploads
                .capture(tenant, source, &context, identity, bytes)
                .await
        } else {
            Ok(())
        };
        let result = if captured.is_ok() {
            receipt.outcome.as_str()
        } else {
            "error"
        };
        self.status
            .finish(tenant, source, worker, replica, &receipt.token, result)
            .await?;
        captured
    }
}

impl Receipt {
    fn observation<'a>(
        &'a self,
        source: &Source,
        max_bytes: u32,
        bytes: &[u8],
    ) -> Result<Option<&'a str>> {
        ensure!(
            matches!(
                self.outcome.as_str(),
                "success" | "absent" | "error" | "retry" | "rejected"
            ),
            "Unknown acquisition result"
        );
        if source.state == SourceState::Active && self.outcome == "success" {
            let identity =
                self.identity.as_deref().context("Missing observation")?;
            ensure!(
                !bytes.is_empty() &&
                    u32::try_from(bytes.len())? <= max_bytes &&
                    identity == format!("{:x}", Sha256::digest(bytes)),
                "Invalid observation"
            );
            return Ok(Some(identity));
        }
        ensure!(
            self.identity.is_none() && bytes.is_empty(),
            "Unexpected observation"
        );
        Ok(None)
    }
}
