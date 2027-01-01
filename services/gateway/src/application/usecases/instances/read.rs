//! Build a finite projection only after live admission of every participant.
//! There is no shared graph or cache across calls, even for the same actor.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use futures::future::{join_all, try_join_all};
use galadril_ontology::instance::{Instance, InstanceBody, Validated};
use serde_json::{Value, json};

use super::service::{
    Installation, InstanceService, PROJECTION_BATCH, Query, Session,
    canonical_id, page_size,
};
use crate::application::ports::instances::{InstanceCommit, InstanceQuery};
use crate::application::ports::relations_store::{
    GolReference, GraphNodeKind,
};
use crate::application::usecases::gol::instances::{
    Denied, InstanceOperation,
};
use crate::application::usecases::pengolo::{
    Principal, UnavailableAttachment,
};

/// Only immutable context pins and admitted Library references leave
/// traversal.
#[derive(PartialEq, Eq)]
pub(crate) struct LinkedDocuments {
    pub(crate) documents: BTreeSet<String>,
    installation_id: String,
    pins: BTreeMap<String, (u64, galadril_ontology::instance::DefinitionPin)>,
}

impl InstanceService {
    /// Admit the exact active record, its fields and each typed endpoint for
    /// a browser projection. A model transfer requires separate admission.
    pub(crate) async fn analytical_instance(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        id: &str,
    ) -> Result<Instance> {
        let session = self.session(actor, installation).await?;
        let row = session.load(id).await?;
        ensure!(row.state == "active", "Inactive record");
        session.read_checked(&row, InstanceOperation::Read).await?;
        ensure!(session.load(id).await? == row, "Stale instance");
        session.recheck_release().await?;
        Ok(row)
    }

    /// Restrict browser search to the live GOL neighborhood. An empty set
    /// would disable the Library's file filter, so it must never reach it.
    pub(crate) async fn linked_documents(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        root: &str,
    ) -> Result<LinkedDocuments> {
        let session = self.session(actor, installation).await?;
        ensure!(session.declaration.documents, "Document links disabled");
        let rows = session.project(root, InstanceOperation::Read).await?;
        let mut documents = BTreeSet::new();
        let mut pins = BTreeMap::new();
        for row in rows {
            documents.extend(row.body.documents);
            pins.insert(row.instance_id, (row.revision, row.definition));
        }
        ensure!(
            (1..=128).contains(&documents.len()),
            "Invalid document scope"
        );
        session.recheck_release().await?;
        Ok(LinkedDocuments {
            documents,
            installation_id: session.scope.installation_id,
            pins,
        })
    }

    /// Check the exact revision and every referenced participant before a
    /// trusted host effect. This method conveys no document or credential
    /// grant.
    ///
    /// # Errors
    /// Denies retired, stale, inaccessible or foreign entities.
    pub(crate) async fn active_root(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        instance_id: &str,
        revision: u64,
        installation_id: uuid::Uuid,
    ) -> Result<galadril_registry::domain::frontend::BusinessContext> {
        let session = self.session(actor, installation).await?;
        let root = session.load(instance_id).await?;
        session.read_checked(&root, InstanceOperation::Read).await?;
        ensure!(
            root.installation_id == installation_id.to_string() &&
                root.definition.kind == "entity" &&
                root.state == "active" &&
                root.revision == revision,
            "Unavailable instance origin"
        );
        session.recheck_release().await?;
        Ok(session.declaration)
    }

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
            Query::Knowledge(question) => {
                let row = session.load(&question.instance_id).await?;
                session.require_scope(&row)?;
                session.require_pin(&row.definition)?;
                ensure!(
                    row.state == "active" && row.definition.kind == "entity",
                    "Inactive anchor"
                );
                let response = self
                    .authority
                    .knowledge(
                        actor,
                        installation,
                        &session.scope,
                        self.store.as_ref(),
                        &row,
                        &question,
                    )
                    .await?;
                ensure!(
                    session.load(&question.instance_id).await? == row,
                    "Stale anchor"
                );
                response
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
                instance_id,
                fields,
                related_to,
                document_id,
                after,
                limit,
            } => {
                let query = InstanceQuery {
                    symbol,
                    instance_id,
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
        staged: &[InstanceCommit],
    ) -> Result<Vec<Instance>> {
        let checked = self
            .checked_endpoints(
                row,
                validated,
                operation,
                staged,
                &[],
                PROJECTION_BATCH,
            )
            .await?;
        Ok(checked.into_iter().map(|(item, _)| item).collect())
    }

    async fn endpoint(
        &self,
        row: &Instance,
        id: &str,
        operation: InstanceOperation,
        staged: &[InstanceCommit],
    ) -> Result<(Instance, Validated)> {
        // Only a host-admitted migration may shadow the live head.
        let target = match staged
            .iter()
            .find(|candidate| candidate.instance.instance_id == id)
        {
            Some(command) => command.instance.clone(),
            None => self.load(id).await?,
        };
        compatible(row, &target)?;
        let validated = self.admit(&target, operation).await?;
        Ok((target, validated))
    }

    /// Check each relationship even when both participants are already
    /// part of this pass. An in-projection target has its own admission,
    /// including document checks, before the pass may return. All other
    /// endpoints still require a live read, including at the depth limit.
    async fn checked_endpoints(
        &self,
        row: &Instance,
        validated: &Validated,
        operation: InstanceOperation,
        staged: &[InstanceCommit],
        members: &[Instance],
        width: usize,
    ) -> Result<Vec<(Instance, Validated)>> {
        let mut links = BTreeMap::new();
        for link in &validated.references {
            if let Some(previous) =
                links.insert(&link.instance_id, &link.target)
            {
                ensure!(previous == &link.target, "Reference type mismatch");
            }
            ensure!(links.len() <= 64, "Reference budget exceeded");
        }
        let mut targets = Vec::with_capacity(links.len());
        let mut iter = links.into_iter();
        ensure!(
            (1..=PROJECTION_BATCH).contains(&width),
            "Invalid read batch"
        );
        while iter.len() > 0 {
            let mut checks = Vec::with_capacity(width);
            for (id, expected) in iter.by_ref().take(width) {
                if let Some(target) =
                    members.iter().find(|item| &item.instance_id == id)
                {
                    compatible(row, target)?;
                    ensure!(
                        &target.definition.target()? == expected,
                        "Reference type mismatch"
                    );
                    continue;
                }
                checks.push(async move {
                    let (target, validated) =
                        self.endpoint(row, id, operation, staged).await?;
                    ensure!(
                        &target.definition.target()? == expected,
                        "Reference type mismatch"
                    );
                    Ok::<_, anyhow::Error>((target, validated))
                });
            }
            // Search filters a denied row but propagates a store failure.
            // Classify failures in canonical endpoint order even if a later
            // lookup finishes first. Never start the next batch on failure.
            for result in join_all(checks).await {
                targets.push(result?);
            }
        }
        Ok(targets)
    }

    async fn recheck_projected(
        &self,
        item: &Instance,
        operation: InstanceOperation,
        members: &[Instance],
    ) -> Result<()> {
        ensure!(
            self.load(&item.instance_id).await? == *item,
            "Stale context"
        );
        let validated = self.admit(item, operation).await?;
        self.checked_endpoints(item, &validated, operation, &[], members, 1)
            .await?;
        Ok(())
    }

    /// The caller already runs a batch of pinned document sources. Keep
    /// endpoint reads serial inside each branch of that same budget.
    pub(super) async fn check_document_member(
        &self,
        row: &Instance,
    ) -> Result<()> {
        let operation = InstanceOperation::Read;
        let validated = self.admit(row, operation).await?;
        self.checked_endpoints(row, &validated, operation, &[], &[], 1)
            .await?;
        Ok(())
    }

    pub(super) async fn read_checked(
        &self,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Vec<Instance>> {
        let validated = self.admit(row, operation).await?;
        self.endpoints(row, &validated, operation, &[]).await
    }

    async fn search(&self, mut query: InstanceQuery) -> Result<Value> {
        self.require_symbol(&query.symbol)?;
        if let Some(id) = &query.instance_id {
            canonical_id(id)?;
        }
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
                        query
                            .instance_id
                            .as_ref()
                            .is_none_or(|id| id == &row.instance_id) &&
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
        let validated = self.admit(&row, operation).await?;
        let links = self
            .checked_endpoints(
                &row,
                &validated,
                operation,
                &[],
                std::slice::from_ref(&row),
                PROJECTION_BATCH,
            )
            .await?;
        let mut projection = Projection::new(row, self.declaration.max_nodes);
        projection.include(self, links, operation).await?;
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
            let edges = self.service.store.search(&self.scope, &query).await?;
            for batch in edges.chunks(PROJECTION_BATCH) {
                // Discover candidates under the actor's read permission.
                // An edge and its new endpoints must fit together. Require
                // transfer on the retained graph during the fresh check
                // below, never on a discarded candidate.
                let checks = batch.iter().map(|edge| async move {
                    ensure!(
                        edge.definition.symbol == *relation &&
                            edge.state == "active",
                        "Invalid relation"
                    );
                    self.admit(edge, InstanceOperation::Read).await
                });
                let validated = try_join_all(checks).await?;
                for record in &validated {
                    ensure!(
                        record
                            .references
                            .iter()
                            .any(|link| link.instance_id == root),
                        "Disconnected relation"
                    );
                }
                projection
                    .extend_edges(self, batch, &validated, operation)
                    .await?;
            }
        }
        // Reject mixed revisions, deletions and revocations during traversal.
        for batch in projection.rows.chunks(PROJECTION_BATCH) {
            let mut checks = Vec::with_capacity(batch.len());
            for item in batch {
                checks.push(self.recheck_projected(
                    item,
                    operation,
                    &projection.rows,
                ));
            }
            try_join_all(checks).await?;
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

    fn insert(&mut self, row: Instance) -> Result<()> {
        ensure!(
            self.remaining() > 0 && self.ids.insert(row.instance_id.clone()),
            "Invalid graph member"
        );
        self.rows.push(row);
        Ok(())
    }

    /// Parallelize only independent edges. Shared endpoints must see every
    /// preceding insertion, including capacity skips and duplicate checks.
    async fn extend_edges(
        &mut self,
        session: &Session<'_>,
        batch: &[Instance],
        validated: &[Validated],
        operation: InstanceOperation,
    ) -> Result<()> {
        ensure!(
            batch.len() == validated.len() && batch.len() <= PROJECTION_BATCH,
            "Invalid edge batch"
        );
        let mut pending = BTreeSet::new();
        let disjoint = batch.len() > 1 &&
            validated.iter().all(|record| {
                record.references.iter().all(|link| {
                    self.ids.contains(&link.instance_id) ||
                        (!batch.iter().any(|edge| {
                            edge.instance_id == link.instance_id
                        }) && pending.insert(&link.instance_id))
                })
            });
        let mut prefetched = if disjoint {
            let reads = batch.iter().zip(validated).map(|(edge, record)| {
                session.checked_endpoints(
                    edge,
                    record,
                    InstanceOperation::Read,
                    &[],
                    &self.rows,
                    1,
                )
            });
            try_join_all(reads).await?.into_iter()
        } else {
            Vec::new().into_iter()
        };
        for (edge, record) in batch.iter().zip(validated) {
            let targets = match prefetched.next() {
                Some(checked) => checked,
                None => {
                    session
                        .checked_endpoints(
                            edge,
                            record,
                            InstanceOperation::Read,
                            &[],
                            &self.rows,
                            PROJECTION_BATCH,
                        )
                        .await?
                },
            };
            if targets.len() < usize::from(self.remaining()) {
                self.include(session, targets, operation).await?;
                self.insert(edge.clone())?;
            }
        }
        Ok(())
    }

    async fn include(
        &mut self,
        session: &Session<'_>,
        rows: Vec<(Instance, Validated)>,
        operation: InstanceOperation,
    ) -> Result<()> {
        let first = self.rows.len();
        let mut references = Vec::new();
        for (row, validated) in rows {
            if self.remaining() > 0 {
                self.insert(row)?;
                references.push(validated);
            }
        }
        let added = self.rows.get(first..).context("Invalid projection")?;
        for (row, validated) in added.iter().zip(references) {
            session
                .checked_endpoints(
                    row,
                    &validated,
                    operation,
                    &[],
                    &self.rows,
                    PROJECTION_BATCH,
                )
                .await?;
        }
        Ok(())
    }
}

fn compatible(row: &Instance, target: &Instance) -> Result<()> {
    ensure!(
        target.state == "active" &&
            target.definition.generation == row.definition.generation &&
            target.definition.sha256 == row.definition.sha256 &&
            target.definition.source_revision ==
                row.definition.source_revision,
        "Incompatible reference"
    );
    Ok(())
}
