//! Govern logical acquisition sources. Registry owns the state machine.
//! No request grants standing permission to a future worker.

#[cfg(test)]
mod tests;

use std::collections::BTreeSet;
use std::sync::Arc;

use anyhow::{Context, Result, bail, ensure};
use chrono::Timelike;
use galadril_registry::domain::acquisition::{
    Source, SourceAction, SourceChange, SourceSpec, SourceState, Sources,
};
use sha2::{Digest, Sha256};

use super::audit::{AuditAction, AuditService, AuditTarget};
use super::authorization::{Authorization, Permission, QueryContext};
use super::gol::GolService;
use super::gol::ingestion::{Destination, supplied_field};
use super::identity::{IdentityService, IdentityUnavailable};
use crate::application::ports::source_status::SourceStatusStore;
use crate::application::ports::sources::{Rejection, SourceRegistry};
use crate::domain::source_policy::{Connection, Connector, SourcePolicy};

#[derive(Debug)]
struct StaleGeneration;

impl std::fmt::Display for StaleGeneration {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Stale acquisition generation")
    }
}

impl std::error::Error for StaleGeneration {}

#[derive(Debug)]
struct Denied;

impl std::fmt::Display for Denied {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Acquisition denied")
    }
}

impl std::error::Error for Denied {}

/// Resolve published GOL routes under the named principal's current facts.
#[async_trait::async_trait]
trait SourceDestinations: Send + Sync {
    fn permits_classification(
        &self,
        tenant: &str,
        spec: &SourceSpec,
    ) -> Result<bool>;

    async fn destinations(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        group: &str,
        pin: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>>;
}

#[async_trait::async_trait]
impl SourceDestinations for GolService {
    fn permits_classification(
        &self,
        tenant: &str,
        spec: &SourceSpec,
    ) -> Result<bool> {
        self.permits_source_classification(
            tenant,
            &spec.group,
            &spec.classification,
        )
    }

    async fn destinations(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        group: &str,
        pin: Option<&SourceSpec>,
    ) -> Result<Vec<Destination>> {
        if let Some(spec) = pin {
            return self
                .acquisition_destinations(tenant, user, facts, spec)
                .await;
        }
        self.upload_destinations(tenant, user, facts, Some(group))
            .await
    }
}

/// A connector with just the connections delegated to this tenant.
pub(crate) struct Entry<'a> {
    pub connector: &'a Connector,
    pub connections: Vec<&'a Connection>,
}

/// Management remains available when a binding can no longer be disclosed.
pub(crate) struct VisibleSource {
    pub id: String,
    pub version: u64,
    pub state: SourceState,
    pub status: String,
    pub spec: Option<SourceSpec>,
}

/// Projection assembled only for an authorized tenant administrator.
pub(crate) struct Overview<'a> {
    pub revision: String,
    pub items: Vec<VisibleSource>,
    pub catalog: Vec<Entry<'a>>,
    pub destinations: Vec<Destination>,
}

/// A connection test schedules read-only work without publishing a revision.
enum Operation {
    Test,
    Change(SourceAction, Option<Box<SourceSpec>>),
}

impl Operation {
    fn parse(name: &str, spec: Option<SourceSpec>) -> Result<Self> {
        let action = match name {
            "create" => SourceAction::Create,
            "update" => SourceAction::Update,
            "validate" => SourceAction::Validate,
            "activate" => SourceAction::Activate,
            "suspend" => SourceAction::Suspend,
            "revoke" => SourceAction::Revoke,
            "delete" => SourceAction::Delete,
            "test" if spec.is_none() => return Ok(Self::Test),
            _ => bail!("Unknown source operation"),
        };
        ensure!(
            matches!(action, SourceAction::Create | SourceAction::Update) ==
                spec.is_some(),
            "Invalid source configuration"
        );
        if let Some(value) = &spec {
            value.validate()?;
        }
        Ok(Self::Change(action, spec.map(Box::new)))
    }
}

/// Browser commands carry a tenant head, never a tenant, owner or worker.
pub(crate) struct Command {
    pub id: String,
    pub expected: String,
    pub action: String,
    pub spec: Option<SourceSpec>,
}

/// Enforces live identity, tenant policy and GOL authorization at each use.
pub(crate) struct SourceService {
    registry: Arc<dyn SourceRegistry>,
    gol: Arc<dyn SourceDestinations>,
    auth: Arc<dyn Authorization>,
    identity: Arc<IdentityService>,
    policy: Arc<SourcePolicy>,
    status: Arc<dyn SourceStatusStore>,
    audit: Arc<AuditService>,
}

fn background() -> QueryContext {
    QueryContext {
        hour_utc: i64::from(chrono::Utc::now().hour()),
        request_id: uuid::Uuid::new_v4().simple().to_string(),
        ..QueryContext::default()
    }
}

fn supported(item: &Destination) -> bool {
    item.group.is_some() &&
        item.route.as_ref().is_some_and(|route| !route.attach_only) &&
        !item.contract.metadata.iter().any(|key| supplied_field(key))
}

fn matches_pin(spec: &SourceSpec, item: &Destination) -> bool {
    supported(item) &&
        item.group.as_ref() == Some(&spec.group) &&
        item.route.as_ref().is_some_and(|route| {
            route.pipeline_id == spec.pipeline_id &&
                route.revision_id == spec.revision_id &&
                route.source_id == spec.source_id &&
                route.ontology_id == spec.ontology_id &&
                route.symbol_key == spec.symbol_key
        }) &&
        item.contract.accepts(&spec.file_name, &spec.media_type, 1)
}

fn safe_status(status: &str) -> &str {
    match status {
        "idle" | "testing" | "ready" | "running" | "error" => status,
        _ => "unavailable",
    }
}

impl SourceService {
    pub(crate) fn new(
        registry: Arc<dyn SourceRegistry>,
        gol: Arc<GolService>,
        auth: Arc<dyn Authorization>,
        identity: Arc<IdentityService>,
        policy: Arc<SourcePolicy>,
        status: Arc<dyn SourceStatusStore>,
        audit: Arc<AuditService>,
    ) -> Self {
        Self {
            registry,
            gol,
            auth,
            identity,
            policy,
            status,
            audit,
        }
    }

    pub(crate) fn policy(&self) -> &SourcePolicy {
        &self.policy
    }

    /// Internal worker discovery only. Each selection still needs authorize.
    ///
    /// # Errors
    /// Fails if Registry cannot establish a consistent tenant snapshot.
    pub(crate) async fn current(&self, tenant: &str) -> Result<Sources> {
        self.registry.get(tenant).await
    }

    async fn permissions(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        required: &[Permission],
    ) -> Result<()> {
        self.identity.verify_user(tenant, user).await?;
        for permission in required {
            ensure!(
                self.auth
                    .is_authorized(
                        user,
                        tenant,
                        *permission,
                        "tenant",
                        tenant,
                        Some(facts),
                    )
                    .await?,
                Denied
            );
        }
        Ok(())
    }

    async fn pin(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        spec: &SourceSpec,
    ) -> Result<u32> {
        let grant = self.policy.approve(tenant, spec).map_err(|_| Denied)?;
        ensure!(self.gol.permits_classification(tenant, spec)?, Denied);
        let choices = self
            .gol
            .destinations(tenant, user, facts, &spec.group, Some(spec))
            .await?;
        ensure!(
            choices.iter().filter(|d| matches_pin(spec, d)).count() == 1,
            Denied
        );
        Ok(grant.min_interval_seconds)
    }

    /// Explicit denials settle old delivery attempts without retrying.
    ///
    /// # Errors
    /// Propagates authority outages, which must remain retryable.
    pub(crate) async fn active(
        &self,
        tenant: &str,
        source: &Source,
    ) -> Result<bool> {
        if source.state != SourceState::Active {
            return Ok(false);
        }
        match self.authorize(tenant, source).await {
            Ok(_) => Ok(true),
            Err(error)
                if error.is::<StaleGeneration>() ||
                    error.is::<IdentityUnavailable>() ||
                    error.is::<Denied>() =>
            {
                Ok(false)
            },
            Err(error) => Err(error),
        }
    }

    /// Check the exact current owner and generation. A suspended or validated
    /// generation is eligible only for a separately fenced test lease.
    ///
    /// # Errors
    /// Rejects stale snapshots, disabled users and lost grants or bindings.
    pub(crate) async fn authorize(
        &self,
        tenant: &str,
        source: &Source,
    ) -> Result<QueryContext> {
        ensure!(
            matches!(
                source.state,
                SourceState::Validated |
                    SourceState::Suspended |
                    SourceState::Active
            ) && self.current(tenant).await?.items.contains(source),
            StaleGeneration
        );
        self.owner(tenant, source).await
    }

    async fn owner(
        &self,
        tenant: &str,
        source: &Source,
    ) -> Result<QueryContext> {
        let facts = background();
        self.permissions(tenant, &source.owner, &facts, &[Permission::Ingest])
            .await?;
        self.pin(tenant, &source.owner, &facts, &source.spec)
            .await?;
        Ok(facts)
    }

    async fn admin(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
    ) -> Result<()> {
        self.permissions(
            tenant,
            user,
            facts,
            &[Permission::Manage, Permission::Ingest],
        )
        .await
    }

    /// Read current logical definitions, including unavailable configurations
    /// so administrators can still suspend or revoke them.
    ///
    /// # Errors
    /// Rejects inactive actors, insufficient grants and lost snapshots.
    pub(crate) async fn view(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
    ) -> Result<Overview<'_>> {
        self.admin(tenant, user, facts).await?;
        let sources = self.current(tenant).await?;
        Ok(self.project(tenant, user, facts, sources, None).await)
    }

    async fn project(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        sources: Sources,
        changed: Option<&str>,
    ) -> Overview<'_> {
        let connections = self
            .policy
            .connections
            .iter()
            .filter(|connection| connection.tenant == tenant);
        let groups: BTreeSet<_> = connections
            .clone()
            .map(|connection| connection.group.as_str())
            .collect();
        let catalog = self
            .policy
            .catalog
            .iter()
            .map(|connector| Entry {
                connector,
                connections: connections
                    .clone()
                    .filter(|connection| connection.connector == connector.id)
                    .collect(),
            })
            .filter(|entry| {
                entry.connector.family != "plugin" ||
                    !entry.connections.is_empty()
            })
            .collect();

        let mut destinations = Vec::new();
        for group in groups {
            // Authority outages hide destinations, never block revocation.
            if let Ok(choices) = self
                .gol
                .destinations(tenant, user, facts, group, None)
                .await
            {
                destinations.extend(choices.into_iter().filter(supported));
            }
        }
        let mut items = Vec::new();
        for source in sources.items {
            let retired = matches!(
                source.state,
                SourceState::Revoked | SourceState::Deleted
            );
            // Advance the generation fence even for a newly retired source.
            // Registry remains authoritative if the health store is down.
            let status = if retired && changed != Some(source.id.as_str()) {
                "idle".to_owned()
            } else {
                let value = self.status.status(tenant, &source).await;
                value
                    .as_deref()
                    .map_or("unavailable", safe_status)
                    .to_owned()
            };
            if source.state != SourceState::Deleted {
                let approved =
                    self.policy.approve(tenant, &source.spec).is_ok() &&
                        matches!(
                            self.gol
                                .permits_classification(tenant, &source.spec),
                            Ok(true)
                        ) &&
                        destinations
                            .iter()
                            .any(|d| matches_pin(&source.spec, d));
                let health = if approved {
                    status
                } else {
                    "unavailable".to_owned()
                };
                items.push(VisibleSource {
                    id: source.id,
                    version: source.version,
                    state: source.state,
                    status: health,
                    spec: approved.then_some(source.spec),
                });
            }
        }

        Overview {
            revision: sources.revision,
            catalog,
            items,
            destinations,
        }
    }

    /// Audit before dispatch. Never persist arbitrary operation names,
    /// credentials, payloads, endpoints or caller-supplied failure messages.
    ///
    /// # Errors
    /// Rejects failed admission, conflicts and unavailable audit or storage.
    pub(crate) async fn change(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        command: Command,
    ) -> Result<Overview<'_>> {
        let operation = Operation::parse(&command.action, command.spec)?;
        let target = AuditTarget::new(
            AuditAction::ManageAcquisitionSource,
            "acquisition",
            format!("{:x}", Sha256::digest(command.id.as_bytes())),
        )
        .with_details(serde_json::json!({"operation": command.action}));
        let audit = self.audit.begin(tenant, user, target, facts).await?;
        if let Err(error) = self.admin(tenant, user, facts).await {
            audit.denied("source_denied").await?;
            return Err(error);
        }
        let result = self
            .apply(
                tenant,
                user,
                facts,
                &command.id,
                &command.expected,
                operation,
            )
            .await;
        match result {
            Ok(sources) => {
                audit
                    .succeeded_with_revision_id(sources.revision.clone())
                    .await?;
                Ok(self
                    .project(tenant, user, facts, sources, Some(&command.id))
                    .await)
            },
            Err(error) => {
                audit.failed("source_change_failed").await?;
                Err(error)
            },
        }
    }

    async fn apply(
        &self,
        tenant: &str,
        user: &str,
        facts: &QueryContext,
        id: &str,
        expected: &str,
        operation: Operation,
    ) -> Result<Sources> {
        let head = self.current(tenant).await?;
        ensure!(head.revision == expected, Rejection::Conflict);
        let existing = || {
            head.items
                .iter()
                .find(|s| s.id == id)
                .context("Source missing")
        };
        let Operation::Change(action, spec) = operation else {
            let source = existing()?;
            ensure!(
                matches!(
                    source.state,
                    SourceState::Validated | SourceState::Suspended
                ),
                "Source not testable"
            );
            let minimum = self.pin(tenant, user, facts, &source.spec).await?;
            self.authorize(tenant, source).await?;
            self.status.probe(tenant, source, minimum).await?;
            return Ok(head);
        };

        if let Some(value) = &spec {
            if action == SourceAction::Update {
                self.pin(tenant, user, facts, &existing()?.spec).await?;
            }
            self.pin(tenant, user, facts, value).await?;
        } else if matches!(
            action,
            SourceAction::Validate | SourceAction::Activate
        ) {
            let source = existing()?;
            self.pin(tenant, user, facts, &source.spec).await?;
            self.owner(tenant, source).await?;
        }

        let change = SourceChange {
            id: id.to_owned(),
            action,
            spec: spec.map(|value| *value),
        };
        self.registry.change(tenant, user, expected, change).await
    }
}
