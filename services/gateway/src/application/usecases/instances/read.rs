//! Build a finite projection only after live admission of every participant.
//! There is no shared graph or cache across calls, even for the same actor.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::{Instance, InstanceBody, Validated};
use serde_json::{Value, json};

use super::service::{
    Installation, InstanceService, Query, Session, canonical_id, page_size,
};
use crate::application::ports::instances::InstanceQuery;
use crate::application::ports::relations_store::{
    GolReference, GraphNodeKind,
};
use crate::application::usecases::gol::instances::{
    Denied, InstanceOperation,
};
use crate::application::usecases::pengolo::{
    Principal, UnavailableAttachment,
};

impl InstanceService {
    /// Rebuilds the projection for a model sink, including all endpoint
    /// checks.
    pub(crate) async fn model_context(
        &self,
        actor: &Principal<'_>,
        selection: &Installation,
        instance_id: &str,
    ) -> Result<Value> {
        self.query(
            actor,
            selection,
            Query::ModelContext {
                instance_id: instance_id.to_owned(),
            },
        )
        .await
    }

    pub(crate) async fn query(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        query: Query,
    ) -> Result<Value> {
        let session = self.session(actor, installation).await?;
        let result = match query {
            Query::Describe { symbol } => {
                session.require_symbol(&symbol)?;
                let (definition, schema) = self
                    .authority
                    .describe(actor, &session.declaration.ontology_id, &symbol)
                    .await?;
                session.require_pin(&definition)?;
                ensure!(definition.symbol == symbol, "Unrelated definition");
                json!({ "definition": definition, "schema": schema })
            },
            Query::Get { instance_id } => {
                let row = session.load(&instance_id).await?;
                session.read_checked(&row, InstanceOperation::Read).await?;
                serde_json::to_value(row)?
            },
            Query::EntityReference { instance_id } => {
                let row = session.load(&instance_id).await?;
                session.read_checked(&row, InstanceOperation::Read).await?;
                ensure!(row.state == "active", "Inactive record");
                let pin = row.definition;
                let reference = GolReference {
                    symbol_key: format!("{}::{}", pin.ontology_id, pin.symbol),
                    tenant_id: row.tenant_id,
                    ontology_id: pin.ontology_id,
                    ontology_version: pin.module_version,
                    source_revision: pin.source_revision,
                    generation_id: pin.generation,
                    symbol_kind: pin.kind,
                };
                reference.validate(actor.tenant, GraphNodeKind::Entity)?;
                serde_json::to_value(reference)?
            },
            Query::GraphSearch {
                instance_id,
                query,
                space_ids,
                limit,
            } => {
                let count = page_size(limit, session.declaration.max_nodes)?;
                session
                    .graph_search(&instance_id, &query, &space_ids, count)
                    .await?
            },
            Query::Search {
                symbol,
                fields,
                related_to,
                document_id,
                after,
                limit,
            } => {
                let query = InstanceQuery {
                    symbol,
                    fields,
                    related_to,
                    document_id,
                    after,
                    limit: page_size(limit, session.declaration.max_nodes)?,
                };
                session.search(query).await?
            },
            Query::Context { instance_id } => {
                session
                    .context(&instance_id, InstanceOperation::Read)
                    .await?
            },
            Query::ModelContext { instance_id } => {
                session
                    .context(&instance_id, InstanceOperation::Model)
                    .await?
            },
        };
        session.recheck_release().await?;
        Ok(result)
    }
}

impl Session<'_> {
    /// Validate every direct reference independently. Cycles do not cause
    /// recursive reads. A row is never evidence of authority over its target.
    pub(super) async fn endpoints(
        &self,
        row: &Instance,
        validated: &Validated,
        operation: InstanceOperation,
    ) -> Result<Vec<Instance>> {
        let mut endpoints = BTreeMap::new();
        for link in &validated.references {
            if !endpoints.contains_key(&link.instance_id) {
                ensure!(endpoints.len() < 64, "Reference budget exceeded");
                let target = self.load(&link.instance_id).await?;
                ensure!(
                    target.state == "active" &&
                        target.definition.generation ==
                            row.definition.generation &&
                        target.definition.sha256 == row.definition.sha256 &&
                        target.definition.source_revision ==
                            row.definition.source_revision,
                    "Incompatible reference"
                );
                self.admit(&target, operation).await?;
                endpoints.insert(link.instance_id.clone(), target);
            }
            let target = endpoints
                .get(&link.instance_id)
                .context("Reference unavailable")?;
            ensure!(
                target.definition.target()? == link.target,
                "Reference type mismatch"
            );
        }
        Ok(endpoints.into_values().collect())
    }

    pub(super) async fn read_checked(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Vec<Instance>> {
        let validated = self.admit(row, operation).await?;
        self.endpoints(row, &validated, operation).await
    }

    async fn search(&self, mut query: InstanceQuery) -> Result<Value> {
        self.require_symbol(&query.symbol)?;
        if let Some(after) = &query.after {
            canonical_id(after)?;
        }
        if let Some(id) = &query.related_to {
            let target = self.load(id).await?;
            self.read_checked(&target, InstanceOperation::Read).await?;
        }
        if let Some(id) = &query.document_id {
            self.document(id).await?;
        }
        // Filter field values only after admission. Otherwise a changing
        // result count can reveal a revoked value without returning its row.
        let filters = std::mem::take(&mut query.fields);
        ensure!(filters.len() <= 64, "Too many predicates");
        let limit = usize::from(query.limit);
        let mut matches = Vec::new();
        let mut budget = 256usize;
        while budget > 0 {
            query.limit = 64;
            let candidates =
                self.service.store.search(&self.scope, &query).await?;
            let count = candidates.len();
            for row in candidates {
                ensure!(
                    row.definition.symbol == query.symbol &&
                        row.state == "active",
                    "Unexpected row"
                );
                query.after = Some(row.instance_id.clone());
                if let Err(error) =
                    self.read_checked(&row, InstanceOperation::Read).await
                {
                    if error.is::<Denied>() ||
                        error.is::<UnavailableAttachment>()
                    {
                        continue;
                    }
                    return Err(error);
                }
                if filters.iter().all(|(name, value)| {
                    row.body.fields.get(name) == Some(value)
                }) {
                    matches.push(row);
                    if matches.len() == limit {
                        return Ok(serde_json::to_value(matches)?);
                    }
                }
            }
            if count < usize::from(query.limit) {
                return Ok(serde_json::to_value(matches)?);
            }
            budget = budget.saturating_sub(count);
        }
        query.limit = 1;
        ensure!(
            self.service
                .store
                .search(&self.scope, &query)
                .await?
                .is_empty(),
            "Query budget exhausted"
        );
        Ok(serde_json::to_value(matches)?)
    }

    async fn context(
        &self,
        root: &str,
        operation: InstanceOperation,
    ) -> Result<Value> {
        let rows = self.project(root, operation).await?;
        Ok(json!({"version":1,"instances":rows}))
    }

    pub(super) async fn project(
        &self,
        root: &str,
        operation: InstanceOperation,
    ) -> Result<Vec<Instance>> {
        let row = self.load(root).await?;
        ensure!(
            row.state == "active" &&
                self.require_symbol(&row.definition.symbol)? == "entity",
            "Invalid context root"
        );
        let links = self.read_checked(&row, operation).await?;
        let mut projection = Projection::new(row, self.declaration.max_nodes);
        for link in links {
            projection.include(self, link, operation).await?;
        }
        for relation in &self.declaration.relations {
            let remaining = projection.remaining();
            if remaining == 0 {
                break;
            }
            let query = InstanceQuery {
                symbol: relation.clone(),
                related_to: Some(root.to_owned()),
                limit: remaining,
                ..InstanceQuery::default()
            };
            for edge in self.service.store.search(&self.scope, &query).await? {
                ensure!(
                    edge.definition.symbol == *relation &&
                        edge.state == "active",
                    "Invalid relation"
                );
                let targets = self.read_checked(&edge, operation).await?;
                ensure!(
                    targets.iter().any(|target| target.instance_id == root),
                    "Disconnected relation"
                );
                if !projection.fits(&targets) {
                    continue;
                }
                for target in targets {
                    projection.include(self, target, operation).await?;
                }
                projection.insert(edge)?;
            }
        }
        // Reject mixed revisions, deletions and revocations during traversal.
        for item in &projection.rows {
            ensure!(
                self.load(&item.instance_id).await? == *item,
                "Stale context"
            );
            self.read_checked(item, operation).await?;
        }
        if operation == InstanceOperation::Model {
            for row in &mut projection.rows {
                row.body = InstanceBody {
                    roles: std::mem::take(&mut row.body.roles),
                    ..InstanceBody::default()
                };
            }
        }
        Ok(projection.rows)
    }
}

struct Projection {
    rows: Vec<Instance>,
    ids: BTreeSet<String>,
    capacity: u8,
}

impl Projection {
    fn new(root: Instance, capacity: u8) -> Self {
        Self {
            ids: BTreeSet::from([root.instance_id.clone()]),
            rows: vec![root],
            capacity,
        }
    }

    fn remaining(&self) -> u16 {
        u16::from(self.capacity)
            .saturating_sub(u16::try_from(self.rows.len()).unwrap_or(u16::MAX))
    }

    fn fits(&self, targets: &[Instance]) -> bool {
        targets
            .iter()
            .filter(|row| !self.ids.contains(&row.instance_id))
            .count() <
            usize::from(self.remaining())
    }

    fn insert(&mut self, row: Instance) -> Result<()> {
        ensure!(
            self.remaining() > 0 && self.ids.insert(row.instance_id.clone()),
            "Invalid graph member"
        );
        self.rows.push(row);
        Ok(())
    }

    async fn include(
        &mut self,
        session: &Session<'_>,
        row: Instance,
        operation: InstanceOperation,
    ) -> Result<()> {
        if self.ids.contains(&row.instance_id) {
            ensure!(self.rows.contains(&row), "Inconsistent traversal");
        } else if self.remaining() > 0 {
            session.read_checked(&row, operation).await?;
            self.insert(row)?;
        }
        Ok(())
    }
}
