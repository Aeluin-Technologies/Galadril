use std::collections::BTreeMap;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceBody, Validated,
};
use galadril_registry::domain::frontend::BusinessContext;
use serde::Deserialize;
use serde_json::Value;
use uuid::Uuid;

use super::access::{Authority, LiveAuthority};
use crate::application::ports::instances::{InstanceScope, InstanceStore};
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;

/// Explicit selectors, resolved against the authenticated tenant on every use.
#[derive(Clone, Deserialize)]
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
}

/// Coordinates the transactional store with live, operation-specific
/// admission.
pub(crate) struct InstanceService {
    pub(super) store: Arc<dyn InstanceStore>,
    pub(super) authority: Box<dyn Authority>,
    pub(super) embeddings: Option<super::graph_search::GraphRuntime>,
}

pub(super) struct Session<'a> {
    pub(super) service: &'a InstanceService,
    pub(super) actor: &'a Principal<'a>,
    pub(super) installation: &'a Installation,
    pub(super) declaration: BusinessContext,
    pub(super) scope: InstanceScope,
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
        canonical_id(&installation.workspace_id)?;
        let declaration = self.authority.release(actor, installation).await?;
        let scope = InstanceScope {
            tenant_id: actor.tenant.into(),
            owner_id: actor.user.into(),
            workspace_id: installation.workspace_id.clone(),
            capability_id: installation.capability_id.clone(),
            installation_id: installation.revision.clone(),
        };
        Ok(Session {
            service: self,
            actor,
            installation,
            declaration,
            scope,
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
            definition.ontology_id == self.declaration.ontology_id &&
                self.require_symbol(&definition.symbol)? == definition.kind,
            "Undeclared definition"
        );
        Ok(())
    }

    pub(super) async fn recheck_release(&self) -> Result<()> {
        let current = self
            .service
            .authority
            .release(self.actor, self.installation)
            .await?;
        ensure!(current == self.declaration, "Changed release");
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
        ensure!(
            self.declaration.documents &&
                galadril_ontology::instance::valid_document_id(id),
            "Invalid attachment"
        );
        self.service
            .authority
            .document(self.actor, &self.scope.workspace_id, id)
            .await
    }

    pub(super) async fn admit_record(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        ensure!(
            row.tenant_id == self.scope.tenant_id &&
                row.actor_id == self.scope.owner_id &&
                row.installation_id == self.scope.installation_id &&
                row.workspace_id == self.scope.workspace_id,
            "Invalid scope"
        );
        self.require_pin(&row.definition)?;
        self.service
            .authority
            .admit(self.actor, row, operation)
            .await
    }

    pub(super) async fn admit(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        let validated = self.admit_record(row, operation).await?;
        for document in &row.body.documents {
            self.document(document).await?;
        }
        Ok(validated)
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/plugin_instances/mod.rs"]
mod tests;
