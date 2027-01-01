use std::collections::BTreeMap;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use futures::future::join_all;
use galadril_ontology::archive::remote::Generation;
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceBody, Validated,
};
use galadril_registry::domain::frontend::BusinessContext;
use serde::Deserialize;
use serde_json::Value;
use tokio::sync::Semaphore;
use uuid::Uuid;

use super::access::{Authority, LiveAuthority};
use crate::application::ports::instances::{InstanceScope, InstanceStore};
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;
use crate::domain::instance_workspace::Workspace;

/// Resolve release and workspace against the authenticated tenant on each use.
#[derive(Clone, Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Installation {
    pub capability_id: String,
    pub version: String,
    pub revision: String,
    pub workspace_id: String,
}

/// Exact equality and traversal are separate from associative retrieval.
#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Query {
    Knowledge(crate::application::usecases::gol::instances::Question),
    Describe {
        symbol: String,
    },
    Get {
        instance_id: String,
    },
    EntityReference {
        instance_id: String,
    },
    GraphSearch {
        instance_id: String,
        query: String,
        space_ids: Vec<String>,
        limit: Option<u16>,
    },
    Search {
        symbol: String,
        instance_id: Option<String>,
        #[serde(default)]
        fields: BTreeMap<String, Value>,
        related_to: Option<String>,
        document_id: Option<String>,
        after: Option<String>,
        limit: Option<u16>,
    },
    Context {
        instance_id: String,
    },
    ModelContext {
        instance_id: String,
    },
}

/// A full replacement, conditional on both the revision and the exact pin.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Replacement {
    pub(super) request_id: String,
    pub(super) instance_id: String,
    pub(super) expected_revision: u64,
    pub(super) definition: DefinitionPin,
    pub(super) state: String,
    pub(super) body: InstanceBody,
    pub(super) migrate_from: Option<DefinitionPin>,
    pub(super) document_import:
        Option<crate::application::ports::instances::DocumentImport>,
}

/// Coordinates the transactional store with live, operation-specific
/// admission.
pub(crate) struct InstanceService {
    pub(super) store: Arc<dyn InstanceStore>,
    pub(super) authority: Box<dyn Authority>,
    pub(super) embeddings: Option<super::graph_search::GraphRuntime>,
}

/// A single traversal shares its document capacity across relation endpoints.
pub(super) const PROJECTION_BATCH: usize = 4;

pub(super) struct Session<'a> {
    pub(super) service: &'a InstanceService,
    pub(super) actor: &'a Principal<'a>,
    pub(super) installation: &'a Installation,
    pub(super) declaration: BusinessContext,
    ontology_generation: Option<Generation>,
    pub(super) scope: InstanceScope,
    workspace: Workspace,
    document_permits: Semaphore,
}

pub(super) fn canonical_id(value: &str) -> Result<Uuid> {
    let id = Uuid::parse_str(value)?;
    ensure!(!id.is_nil() && id.to_string() == value, "Invalid identity");
    Ok(id)
}

pub(super) fn page_size(limit: Option<u16>, max_nodes: u8) -> Result<u16> {
    let cap = u16::from(max_nodes);
    let count = limit.unwrap_or(cap);
    ensure!((1..=cap).contains(&count), "Invalid page size");
    Ok(count)
}

impl InstanceService {
    pub(crate) fn new(
        store: Arc<dyn InstanceStore>,
        gol: Arc<crate::application::usecases::gol::GolService>,
        pipelines: Arc<
            crate::application::usecases::pipelines::PipelineService,
        >,
        pengolo: Arc<crate::application::usecases::pengolo::PengoloService>,
    ) -> Self {
        Self {
            store,
            embeddings: None,
            authority: Box::new(LiveAuthority {
                gol,
                pipelines,
                pengolo,
            }),
        }
    }

    pub(super) async fn session<'a>(
        &'a self,
        actor: &'a Principal<'a>,
        installation: &'a Installation,
    ) -> Result<Session<'a>> {
        let workspace = Workspace::parse(&installation.workspace_id)?;
        let (declaration, installation_id, ontology_generation) =
            self.authority.release(actor, installation).await?;
        if let Workspace::Project(id) = workspace {
            self.authority.project_access(actor, id).await?;
        }
        let scope = InstanceScope {
            tenant_id: actor.tenant.into(),
            owner_id: workspace.owner(actor.user)?,
            workspace_id: workspace.id().to_string(),
            capability_id: installation.capability_id.clone(),
            installation_id: installation_id.to_string(),
        };
        Ok(Session {
            service: self,
            actor,
            installation,
            declaration,
            ontology_generation,
            scope,
            workspace,
            document_permits: Semaphore::new(PROJECTION_BATCH),
        })
    }
}

impl Session<'_> {
    pub(super) fn require_symbol(&self, symbol: &str) -> Result<&'static str> {
        if self.declaration.roots.iter().any(|name| name == symbol) {
            Ok("entity")
        } else if self.declaration.relations.iter().any(|name| name == symbol)
        {
            Ok("relation")
        } else {
            anyhow::bail!("Undeclared symbol")
        }
    }

    pub(super) fn require_pin(
        &self,
        definition: &DefinitionPin,
    ) -> Result<()> {
        ensure!(
            self.ontology_generation
                .is_none_or(|generation| generation.to_string() ==
                    definition.generation),
            "Changed approved generation"
        );
        self.require_definition(definition)
    }

    fn require_definition(&self, definition: &DefinitionPin) -> Result<()> {
        ensure!(
            definition.ontology_id == self.declaration.ontology_id &&
                self.require_symbol(&definition.symbol)? == definition.kind,
            "Undeclared definition"
        );
        Ok(())
    }

    pub(super) async fn recheck_release(&self) -> Result<()> {
        if let Workspace::Project(id) = self.workspace {
            self.service
                .authority
                .project_access(self.actor, id)
                .await?;
        }
        let (current, installation_id, ontology_generation) = self
            .service
            .authority
            .release(self.actor, self.installation)
            .await?;
        ensure!(
            current == self.declaration &&
                ontology_generation == self.ontology_generation &&
                installation_id.to_string() == self.scope.installation_id,
            "Changed release"
        );
        Ok(())
    }

    pub(super) async fn load(&self, id: &str) -> Result<Instance> {
        canonical_id(id)?;
        let row = self
            .service
            .store
            .get(&self.scope, id)
            .await?
            .context("Instance unavailable")?;
        ensure!(row.instance_id == id, "Instance mismatch");
        Ok(row)
    }

    pub(super) async fn document(&self, id: &str) -> Result<()> {
        let _permit = self.document_permits.acquire().await?;
        self.document_checksum(id).await.map(|_| ())
    }

    pub(super) async fn document_checksum(
        &self,
        id: &str,
    ) -> Result<Option<[u8; 32]>> {
        ensure!(
            self.declaration.documents &&
                galadril_ontology::instance::valid_document_id(id),
            "Invalid attachment"
        );
        self.service
            .authority
            .document(self.actor, self.workspace, id)
            .await
    }

    pub(super) async fn admit_record(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        self.require_scope(row)?;
        if operation == InstanceOperation::MigrateFrom {
            self.require_definition(&row.definition)?;
        } else {
            self.require_pin(&row.definition)?;
        }
        self.service
            .authority
            .admit(self.actor, row, operation)
            .await
    }

    pub(super) fn require_scope(&self, row: &Instance) -> Result<()> {
        ensure!(
            row.tenant_id == self.scope.tenant_id &&
                row.actor_id == self.scope.owner_id &&
                row.installation_id == self.scope.installation_id &&
                row.workspace_id == self.scope.workspace_id,
            "Invalid scope"
        );
        Ok(())
    }

    pub(super) async fn admit(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        let validated = self.admit_record(row, operation).await?;
        // Every pass obtains fresh decisions. Preserve source order when
        // reporting errors, even if a later document returns first.
        for batch in row.body.documents.chunks(PROJECTION_BATCH) {
            let mut checks = Vec::with_capacity(batch.len());
            for id in batch {
                checks.push(self.document(id));
            }
            for result in join_all(checks).await {
                result?;
            }
        }
        Ok(validated)
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/plugin_instances/mod.rs"]
mod tests;
