//! Cross-domain search use cases.
//!
//! Security model:
//! - DB queries are tenant_id constrained.
//! - Entity evidence is visible only when both its identity and originating
//!   event are authorized through SpiceDB/Loth.

use std::hash::{Hash, Hasher};
use std::sync::{Arc, OnceLock, Weak};

use anyhow::{Context, Result, bail};
use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::gol::redact_worker_provenance;
use crate::application::ports::embedding_generator::EmbeddingGenerator;
use crate::application::ports::entity_state_store::EntityStateStore;
use crate::application::ports::search_store::{
    EmbeddingRow, EventRow, SearchStore,
};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};

const HARD_LIMIT: usize = 50;
const SEARCH_BATCH: usize = 32;
const SEARCH_SCAN_LIMIT: usize = 1024;

/// Traversal order is encoded numerically in existing continuation tokens.
#[derive(Clone, Copy, Serialize, Deserialize)]
#[serde(try_from = "u8", into = "u8")]
enum SearchPhase {
    States = 0,
    Events = 1,
    Embeddings = 2,
}

impl TryFrom<u8> for SearchPhase {
    type Error = &'static str;

    fn try_from(value: u8) -> std::result::Result<Self, Self::Error> {
        match value {
            0 => Ok(Self::States),
            1 => Ok(Self::Events),
            2 => Ok(Self::Embeddings),
            _ => Err("Invalid search cursor phase"),
        }
    }
}

impl From<SearchPhase> for u8 {
    fn from(phase: SearchPhase) -> Self {
        phase as u8
    }
}

impl SearchPhase {
    fn next(self) -> Option<Self> {
        match self {
            Self::States => Some(Self::Events),
            Self::Events => Some(Self::Embeddings),
            Self::Embeddings => None,
        }
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SearchCursor {
    scope: String,
    phase: SearchPhase,
    offset: u32,
}

#[derive(Debug, Clone, PartialEq)]
pub enum GlobalSearchHit {
    EntityState {
        entity_id: String,
        state: Value,
        state_type: Option<String>,
    },
    Event {
        event_id: String,
        event_type: String,
        event_time_ms: i64,
        properties: Value,
    },
    Embedding {
        entity_id: String,
        modality: String,
        created_at_ms: i64,
        metadata: Value,
        score: f32,
    },
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct StructuredSearchQuery<'a> {
    pub text: Option<&'a str>,
    pub entity_id: Option<&'a str>,
    pub event_type: Option<&'a str>,
    pub modality: Option<&'a str>,
}

impl<'a> StructuredSearchQuery<'a> {
    /// Trims optional filters and requires at least one retrieval constraint.
    fn normalized(self) -> Result<Self> {
        /// Removes blank optional string filters without allocating.
        fn present(value: Option<&str>) -> Option<&str> {
            value.map(str::trim).filter(|value| !value.is_empty())
        }

        let normalized = Self {
            text: present(self.text),
            entity_id: present(self.entity_id),
            event_type: present(self.event_type),
            modality: present(self.modality),
        };
        if normalized.text.is_none() &&
            normalized.entity_id.is_none() &&
            normalized.event_type.is_none()
        {
            bail!("structured search requires text, entity_id, or event_type");
        }
        Ok(normalized)
    }
}

#[derive(Debug, Default, Clone, PartialEq, Eq)]
struct ParsedQuery<'a> {
    free_text: &'a str,
    entity_id: Option<&'a str>,
    event_type: Option<&'a str>,
    modality: Option<&'a str>,
}

/// Parses the legacy compact filter syntax into structured search fields.
fn parse_global_query(q: &str) -> ParsedQuery<'_> {
    // Tokens are `key:value` separated by whitespace.
    let mut out = ParsedQuery {
        free_text: q.trim(),
        ..Default::default()
    };

    // Fast path: if no ':' exists, treat as plain text.
    if !out.free_text.contains(':') {
        return out;
    }

    let mut first_filter_start = None;
    let mut first_free_start = None;
    let mut cursor = 0usize;

    // Scan tokens by whitespace; keep the first occurrence of known keys.
    for part in out.free_text.split_whitespace() {
        let Some(relative_start) = out.free_text[cursor..].find(part) else {
            break;
        };
        let part_start = cursor + relative_start;
        cursor = part_start + part.len();
        let recognized = if let Some((k, v)) = part.split_once(':') {
            match k {
                "entity_id" if out.entity_id.is_none() => {
                    out.entity_id = Some(v);
                    true
                },
                "event" if out.event_type.is_none() => {
                    out.event_type = Some(v);
                    true
                },
                "modality" if out.modality.is_none() => {
                    out.modality = Some(v);
                    true
                },
                _ => false,
            }
        } else {
            false
        };
        if recognized {
            first_filter_start.get_or_insert(part_start);
        } else {
            first_free_start.get_or_insert(part_start);
        }
    }

    if let Some(free_start) = first_free_start {
        out.free_text = match first_filter_start {
            Some(filter_start) if free_start < filter_start => {
                out.free_text[free_start..filter_start].trim()
            },
            _ => out.free_text[free_start..].trim(),
        };
    } else if first_filter_start.is_some() {
        out.free_text = "";
    }

    out
}

pub struct SearchService {
    states: Arc<dyn EntityStateStore>,
    pub(super) store: Arc<dyn SearchStore>,
    embed: Arc<dyn EmbeddingGenerator>,
    pub(super) auth: Arc<dyn Authorization>,
    pub(super) memory: OnceLock<Weak<dyn crate::application::ports::conversation_agent::ConversationAgent>>,
}

impl SearchService {
    /// Reads shared descriptors while checking administrative visibility live.
    #[tracing::instrument(skip_all)]
    pub async fn navigation(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        query: &str,
    ) -> Result<Vec<(&'static crate::domain::navigation::NavigationEntry, i32)>>
    {
        let catalog = crate::domain::navigation::NavigationCatalog::builtin()?;
        let administrator = self
            .auth
            .is_authorized(
                user,
                tenant,
                Permission::Manage,
                "tenant",
                tenant,
                Some(context),
            )
            .await?;
        let hits = catalog.search(query, administrator);
        tracing::debug!(
            available = catalog.visible(administrator).count(),
            returned = hits.len(),
            "Navigation catalog searched"
        );
        Ok(hits)
    }

    /// Creates the search service from tenant stores and authorization.
    pub fn new(
        states: Arc<dyn EntityStateStore>,
        store: Arc<dyn SearchStore>,
        embed: Arc<dyn EmbeddingGenerator>,
        auth: Arc<dyn Authorization>,
    ) -> Self {
        Self {
            memory: OnceLock::new(),
            states,
            store,
            embed,
            auth,
        }
    }

    /// Keeps each continuation tied to its caller and filters, never to cached
    /// access.
    pub async fn global_search_page(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        query: &str,
        limit: usize,
        after: Option<&str>,
    ) -> Result<crate::application::ports::pagination::Page<GlobalSearchHit>>
    {
        let parsed = parse_global_query(query);
        self.structured_search_page(
            tenant,
            user,
            context,
            StructuredSearchQuery {
                text: (!parsed.free_text.is_empty())
                    .then_some(parsed.free_text),
                entity_id: parsed.entity_id,
                event_type: parsed.event_type,
                modality: parsed.modality,
            },
            limit,
            after,
        )
        .await
    }

    /// Scans bounded source batches so inaccessible rows do not hide later
    /// authorized hits.
    pub async fn structured_search_page(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        query: StructuredSearchQuery<'_>,
        limit: usize,
        after: Option<&str>,
    ) -> Result<crate::application::ports::pagination::Page<GlobalSearchHit>>
    {
        let query = query.normalized()?;
        anyhow::ensure!(
            [
                query.text,
                query.entity_id,
                query.event_type,
                query.modality
            ]
            .into_iter()
            .flatten()
            .all(|value| value.len() <= 4096 &&
                !value.chars().any(char::is_control)),
            "Invalid search constraint"
        );
        let mut hash = std::collections::hash_map::DefaultHasher::new();
        (
            tenant,
            user,
            query.text,
            query.entity_id,
            query.event_type,
            query.modality,
        )
            .hash(&mut hash);
        let scope = format!("{:016x}", hash.finish());
        let mut cursor = if let Some(after) = after {
            anyhow::ensure!(after.len() <= 256, "Invalid search cursor");
            let cursor: SearchCursor =
                serde_json::from_slice(&URL_SAFE_NO_PAD.decode(after)?)?;
            anyhow::ensure!(
                cursor.scope == scope && cursor.offset <= 1_000_000,
                "Invalid search cursor"
            );
            cursor
        } else {
            SearchCursor {
                scope,
                phase: SearchPhase::States,
                offset: 0,
            }
        };
        let limit = limit.clamp(1, HARD_LIMIT);
        let mut items = Vec::with_capacity(limit);
        let mut scanned = 0;
        let mut embedding = None;
        let after = loop {
            if scanned >= SEARCH_SCAN_LIMIT {
                break Some(
                    URL_SAFE_NO_PAD.encode(serde_json::to_vec(&cursor)?),
                );
            }
            let rows: Vec<GlobalSearchHit> = match cursor.phase {
                SearchPhase::States => {
                    let rows = if let Some(entity) = query.entity_id {
                        self.states
                            .latest_states_page(
                                tenant,
                                entity,
                                SEARCH_BATCH,
                                cursor.offset,
                            )
                            .await?
                    } else if let Some(text) = query.text {
                        self.states
                            .search_by_name_page(
                                tenant,
                                text,
                                SEARCH_BATCH,
                                cursor.offset,
                            )
                            .await?
                    } else {
                        Vec::new()
                    };
                    rows.into_iter()
                        .map(|row| GlobalSearchHit::EntityState {
                            entity_id: row.entity_id,
                            state: redact_worker_provenance(row.metadata),
                            state_type: row.state_type,
                        })
                        .collect()
                },
                SearchPhase::Events
                    if query.event_type.is_some() || query.text.is_some() =>
                {
                    self.store
                        .search_events_page(
                            tenant,
                            query.event_type,
                            query.text,
                            SEARCH_BATCH,
                            cursor.offset,
                        )
                        .await?
                        .into_iter()
                        .map(|row| GlobalSearchHit::Event {
                            event_id: row.event_id,
                            event_type: row.event_type,
                            event_time_ms: row.event_time_ms,
                            properties: redact_worker_provenance(
                                row.properties,
                            ),
                        })
                        .collect()
                },
                SearchPhase::Embeddings if query.text.is_some() => {
                    if embedding.is_none() {
                        embedding = Some(
                            self.embed
                                .embed_text(
                                    query
                                        .text
                                        .context("Missing search text")?,
                                )
                                .await?,
                        );
                    }
                    self.store
                        .search_embeddings_page(
                            tenant,
                            query.modality,
                            embedding
                                .as_ref()
                                .context("Missing search embedding")?,
                            SEARCH_BATCH,
                            cursor.offset,
                        )
                        .await?
                        .into_iter()
                        .map(|row| GlobalSearchHit::Embedding {
                            entity_id: row.entity_id,
                            modality: row.modality,
                            created_at_ms: row.created_at_ms,
                            metadata: redact_worker_provenance(row.metadata),
                            score: row.score,
                        })
                        .collect()
                },
                SearchPhase::Events | SearchPhase::Embeddings => Vec::new(),
            };
            let exhausted = rows.len() < SEARCH_BATCH;
            for hit in rows {
                if self.hit_visible(tenant, user, context, &hit).await? {
                    if items.len() == limit {
                        return Ok(
                            crate::application::ports::pagination::Page {
                                items,
                                after: Some(
                                    URL_SAFE_NO_PAD
                                        .encode(serde_json::to_vec(&cursor)?),
                                ),
                            },
                        );
                    }
                    items.push(hit);
                }
                cursor.offset = cursor
                    .offset
                    .checked_add(1)
                    .context("Search cursor overflow")?;
                anyhow::ensure!(
                    cursor.offset <= 1_000_000,
                    "Search continuation limit exceeded"
                );
                scanned += 1;
            }
            if exhausted {
                let Some(next) = cursor.phase.next() else {
                    break None;
                };
                cursor.phase = next;
                cursor.offset = 0;
            }
        };
        tracing::debug!(
            returned = items.len(),
            scanned,
            continued = after.is_some(),
            "Search page authorized"
        );
        Ok(crate::application::ports::pagination::Page { items, after })
    }

    /// Originating-event access is required even when an entity itself is
    /// shared.
    async fn hit_visible(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        hit: &GlobalSearchHit,
    ) -> Result<bool> {
        match hit {
            GlobalSearchHit::Event { event_id, .. } => {
                self.auth
                    .is_authorized(
                        user,
                        tenant,
                        Permission::View,
                        "event",
                        event_id,
                        Some(context),
                    )
                    .await
            },
            GlobalSearchHit::EntityState {
                entity_id,
                state,
                state_type,
            } => {
                self.evidence_visible(
                    tenant,
                    user,
                    &QueryContext {
                        entity_id: Some(entity_id.clone()),
                        state_type: state_type.clone(),
                        ..context.clone()
                    },
                    entity_id,
                    state,
                )
                .await
            },
            GlobalSearchHit::Embedding {
                entity_id,
                metadata,
                modality,
                ..
            } => {
                self.evidence_visible(
                    tenant,
                    user,
                    &QueryContext {
                        entity_id: Some(entity_id.clone()),
                        modality: Some(modality.clone()),
                        state_type: None,
                        gis_zone: None,
                        ..context.clone()
                    },
                    entity_id,
                    metadata,
                )
                .await
            },
        }
    }

    /// Parses and executes permission-filtered global search.
    pub async fn global_search(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        query: &str,
        limit: usize,
    ) -> Result<Vec<GlobalSearchHit>> {
        let parsed = parse_global_query(query);
        self.structured_search(
            tenant_id,
            user_id,
            policy_context,
            StructuredSearchQuery {
                text: (!parsed.free_text.is_empty())
                    .then_some(parsed.free_text),
                entity_id: parsed.entity_id,
                event_type: parsed.event_type,
                modality: parsed.modality,
            },
            limit,
        )
        .await
    }

    /// Executes bounded semantic filters and authorizes every result.
    pub async fn structured_search(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        query: StructuredSearchQuery<'_>,
        limit: usize,
    ) -> Result<Vec<GlobalSearchHit>> {
        let query = query.normalized()?;
        let lim = limit.clamp(1, HARD_LIMIT);
        let mut out = Vec::with_capacity(lim);

        let state_rows = if let Some(entity_id) = query.entity_id {
            self.states
                .latest_states_for_entity(tenant_id, entity_id, lim)
                .await
                .context("Failed to fetch entity state history")?
        } else if let Some(text) = query.text {
            self.states
                .search_by_name(tenant_id, text, lim)
                .await
                .context("Failed to search entity states")?
        } else {
            Vec::new()
        };
        for row in state_rows {
            let authorization_context = QueryContext {
                entity_id: Some(row.entity_id.clone()),
                state_type: row.state_type.clone(),
                ..policy_context.clone()
            };
            if self
                .evidence_visible(
                    tenant_id,
                    user_id,
                    &authorization_context,
                    &row.entity_id,
                    &row.metadata,
                )
                .await?
            {
                out.push(GlobalSearchHit::EntityState {
                    entity_id: row.entity_id,
                    state: redact_worker_provenance(row.metadata),
                    state_type: row.state_type,
                });
            }
        }

        if out.len() < lim &&
            (query.event_type.is_some() || query.text.is_some())
        {
            let events = self
                .store
                .search_events(
                    tenant_id,
                    query.event_type,
                    query.text,
                    lim.saturating_sub(out.len()),
                )
                .await
                .context("Failed to search events")?;
            for event in events {
                if self
                    .auth
                    .is_authorized(
                        user_id,
                        tenant_id,
                        Permission::View,
                        "event",
                        &event.event_id,
                        Some(policy_context),
                    )
                    .await
                    .context("Failed to authorize event hit")?
                {
                    out.push(GlobalSearchHit::Event {
                        event_id: event.event_id,
                        event_type: event.event_type,
                        event_time_ms: event.event_time_ms,
                        properties: redact_worker_provenance(event.properties),
                    });
                }
            }
        }

        if let Some(text) = query.text &&
            out.len() < lim
        {
            let embedding = self
                .embed
                .embed_text(text)
                .await
                .context("Failed to embed structured search text")?;
            let rows = self
                .store
                .search_embeddings_top_k(
                    tenant_id,
                    query.modality,
                    &embedding,
                    lim.saturating_sub(out.len()),
                )
                .await
                .context("Failed to search entity embeddings")?;
            self.push_authorized_embeddings(
                tenant_id,
                user_id,
                policy_context,
                rows,
                &mut out,
                lim,
            )
            .await?;
        }
        out.truncate(lim);
        Ok(out)
    }

    /// Appends embedding hits only after per-entity authorization succeeds.
    async fn push_authorized_embeddings(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        rows: Vec<EmbeddingRow>,
        out: &mut Vec<GlobalSearchHit>,
        lim: usize,
    ) -> Result<()> {
        for r in rows {
            if out.len() >= lim {
                break;
            }

            let ctx = QueryContext {
                entity_id: Some(r.entity_id.clone()),
                modality: Some(r.modality.clone()),
                state_type: None,
                gis_zone: None,
                ..policy_context.clone()
            };

            let ok = self
                .evidence_visible(
                    tenant_id,
                    user_id,
                    &ctx,
                    &r.entity_id,
                    &r.metadata,
                )
                .await?;

            if ok {
                out.push(GlobalSearchHit::Embedding {
                    entity_id: r.entity_id,
                    modality: r.modality,
                    created_at_ms: r.created_at_ms,
                    metadata: redact_worker_provenance(r.metadata),
                    score: r.score,
                });
            }
        }
        Ok(())
    }

    /// Returns visible embeddings with private worker provenance removed.
    pub async fn search_embeddings_explicit(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        query_text: &str,
        modality: Option<&str>,
        k: usize,
    ) -> Result<Vec<EmbeddingRow>> {
        let q = query_text.trim();
        if q.is_empty() {
            bail!("query_text is empty");
        }

        let emb = self.embed.embed_text(q).await?;
        let rows = self
            .store
            .search_embeddings_top_k(tenant_id, modality, &emb, k)
            .await?;

        let mut out = Vec::with_capacity(rows.len());
        for mut row in rows {
            let ctx = QueryContext {
                entity_id: Some(row.entity_id.clone()),
                modality: Some(row.modality.clone()),
                state_type: None,
                gis_zone: None,
                ..policy_context.clone()
            };
            let ok = self
                .evidence_visible(
                    tenant_id,
                    user_id,
                    &ctx,
                    &row.entity_id,
                    &row.metadata,
                )
                .await?;
            if ok {
                row.metadata = redact_worker_provenance(row.metadata);
                out.push(row);
            }
        }

        Ok(out)
    }

    /// Returns visible events with private worker provenance removed.
    pub async fn search_events_explicit(
        &self,
        tenant_id: &str,
        user_id: &str,
        policy_context: &QueryContext,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
    ) -> Result<Vec<EventRow>> {
        let rows = self
            .store
            .search_events(tenant_id, event_type, text, limit)
            .await?;
        let mut authorized = Vec::with_capacity(rows.len());
        for mut row in rows {
            if self
                .auth
                .is_authorized(
                    user_id,
                    tenant_id,
                    Permission::View,
                    "event",
                    &row.event_id,
                    Some(policy_context),
                )
                .await?
            {
                row.properties = redact_worker_provenance(row.properties);
                authorized.push(row);
            }
        }
        Ok(authorized)
    }

    /// Requires evidence provenance to be readable independently of a shared
    /// identity.
    async fn evidence_visible(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        metadata: &Value,
    ) -> Result<bool> {
        let Some(event_id) = metadata
            .get("event_id")
            .and_then(Value::as_str)
            .filter(|event_id| !event_id.is_empty())
        else {
            return Ok(false);
        };
        if !self
            .auth
            .is_authorized(
                user_id,
                tenant_id,
                Permission::View,
                "entity_state",
                entity_id,
                Some(context),
            )
            .await
            .context("Failed to authorize entity evidence")?
        {
            return Ok(false);
        }
        self.auth
            .is_authorized(
                user_id,
                tenant_id,
                Permission::View,
                "event",
                event_id,
                Some(context),
            )
            .await
            .context("Failed to authorize originating event")
    }
}

#[cfg(test)]
mod tests {
    use anyhow::{Result, ensure};

    use super::*;
    use crate::application::ports::embedding_generator::Embedding1024;
    use crate::application::ports::entity_state_store::EntityStateRow;
    use crate::application::test_support::{
        AuthorizationDecision, TestAuthorization,
    };

    struct EntityOnlyAuthorization;

    #[async_trait::async_trait]
    impl Authorization for EntityOnlyAuthorization {
        async fn upsert_relationship(
            &self,
            _resource_type: &str,
            _resource_id: &str,
            _relation: &str,
            _subject_type: &str,
            _subject_id: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn delete_relationship(
            &self,
            _resource_type: &str,
            _resource_id: &str,
            _relation: &str,
            _subject_type: &str,
            _subject_id: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn is_authorized(
            &self,
            _user_id: &str,
            _tenant_id: &str,
            _permission: Permission,
            resource_type: &str,
            _resource_id: &str,
            _context: Option<&QueryContext>,
        ) -> Result<bool> {
            Ok(resource_type != "event")
        }

        async fn invalidate_tenant_cache(&self, _tenant_id: &str) {}
    }

    struct MemoryStates;

    #[async_trait::async_trait]
    impl EntityStateStore for MemoryStates {
        async fn search_by_name(
            &self,
            tenant_id: &str,
            _: &str,
            _: usize,
        ) -> Result<Vec<EntityStateRow>> {
            ensure!(tenant_id == "tenant_a");
            Ok(vec![EntityStateRow {
                entity_id: "state-1".to_owned(),
                metadata: serde_json::json!({"name": "alpha", "event_id": "event-1"}),
                state_type: Some("asset".to_owned()),
                created_at_ms: Some(1),
            }])
        }

        async fn latest_states_for_entity(
            &self,
            tenant_id: &str,
            entity_id: &str,
            _: usize,
        ) -> Result<Vec<EntityStateRow>> {
            ensure!(tenant_id == "tenant_a");
            Ok(vec![EntityStateRow {
                entity_id: entity_id.to_owned(),
                metadata: serde_json::json!({"name": "exact", "event_id": "event-1"}),
                state_type: Some("asset".to_owned()),
                created_at_ms: Some(1),
            }])
        }
    }

    struct MemorySearch;

    #[async_trait::async_trait]
    impl SearchStore for MemorySearch {
        async fn evidence_page(
            &self,
            tenant: &str,
            _: &crate::domain::evidence::ValidatedEvidenceFilter,
            _: Option<&str>,
            offset: u32,
            _: usize,
        ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
            ensure!(tenant == "tenant_a");
            Ok(if offset == 0 {
                vec![crate::domain::evidence::EvidenceRow {
                    source_id: "mail-1".into(),
                    event_id: "event-1".into(),
                    event_time_ms: 2,
                    unit_id: "a".repeat(64),
                    title: "Correspondence".into(),
                    text: "Authorized evidence".into(),
                    metadata: serde_json::json!({}),
                    facts: vec![],
                    score: 0.,
                }]
            } else {
                vec![]
            })
        }

        async fn search_events(
            &self,
            tenant_id: &str,
            _: Option<&str>,
            _: Option<&str>,
            _: usize,
        ) -> Result<Vec<EventRow>> {
            ensure!(tenant_id == "tenant_a");
            Ok(vec![EventRow {
                event_id: "event-1".to_owned(),
                event_type: "changed".to_owned(),
                event_time_ms: 2,
                properties: serde_json::json!({"value": 2, "gol_receipt": "private"}),
            }])
        }

        async fn search_embeddings_top_k(
            &self,
            tenant_id: &str,
            _: Option<&str>,
            _: &[f32; 1024],
            _: usize,
        ) -> Result<Vec<EmbeddingRow>> {
            ensure!(tenant_id == "tenant_a");
            Ok(vec![EmbeddingRow {
                id: Some("embedding-1".to_owned()),
                entity_id: "embedding-entity-1".to_owned(),
                modality: "text".to_owned(),
                created_at_ms: 3,
                metadata: serde_json::json!({"source": "verified", "event_id": "event-1", "gol_state_value": "private"}),
                score: 0.25,
            }])
        }
    }

    struct MemoryEmbedding;

    #[async_trait::async_trait]
    impl EmbeddingGenerator for MemoryEmbedding {
        async fn embed_text(&self, text: &str) -> Result<Embedding1024> {
            ensure!(!text.trim().is_empty());
            Ok([0.0; 1024])
        }
    }

    fn service(decision: AuthorizationDecision) -> SearchService {
        SearchService::new(
            Arc::new(MemoryStates),
            Arc::new(MemorySearch),
            Arc::new(MemoryEmbedding),
            TestAuthorization::new(decision),
        )
    }

    #[tokio::test]
    async fn chronology_never_returns_denied_or_cross_scope_evidence()
    -> Result<()> {
        let filter = crate::domain::evidence::EvidenceFilter {
            from_ms: 0,
            until_ms: 1000,
            originator: None,
            participant: None,
            correlation_id: None,
            document_id: None,
            ontology_id: None,
        };
        let context = QueryContext::default();
        let allowed = service(AuthorizationDecision::Allow);
        let page = allowed
            .evidence(
                "tenant_a",
                "user_a",
                &context,
                crate::application::usecases::evidence::EvidenceRequest {
                    filter: filter.clone(),
                    query: None,
                    limit: 1,
                    after: None,
                },
            )
            .await?;
        ensure!(page.items.len() == 1);
        ensure!(
            page.items
                .first()
                .is_some_and(|row| row.event_id == "event-1")
        );
        let denied = service(AuthorizationDecision::Deny)
            .evidence(
                "tenant_a",
                "user_a",
                &context,
                crate::application::usecases::evidence::EvidenceRequest {
                    filter: filter.clone(),
                    query: None,
                    limit: 10,
                    after: None,
                },
            )
            .await?;
        ensure!(denied.items.is_empty());
        ensure!(
            service(AuthorizationDecision::Fail)
                .evidence(
                    "tenant_a",
                    "user_a",
                    &context,
                    crate::application::usecases::evidence::EvidenceRequest {
                        filter: filter.clone(),
                        query: None,
                        limit: 10,
                        after: None
                    }
                )
                .await
                .is_err()
        );
        if let Some(cursor) = page.after {
            ensure!(
                allowed
                    .evidence("tenant_a", "other", &context, crate::application::usecases::evidence::EvidenceRequest { filter, query: None, limit: 1, after: Some(&cursor) })
                    .await
                    .is_err()
            );
        }
        Ok(())
    }

    #[tokio::test]
    async fn navigation_rechecks_administrator_authority_and_never_caches_an_allow()
    -> Result<()> {
        let context = QueryContext::default();
        let allowed = service(AuthorizationDecision::Allow);
        ensure!(
            !allowed
                .navigation("tenant_a", "user_a", &context, "role")
                .await?
                .is_empty()
        );
        let denied = service(AuthorizationDecision::Deny);
        ensure!(
            denied
                .navigation("tenant_a", "user_a", &context, "role")
                .await?
                .is_empty()
        );
        ensure!(
            !denied
                .navigation("tenant_a", "user_a", &context, "documents")
                .await?
                .is_empty()
        );
        let unavailable = service(AuthorizationDecision::Fail);
        ensure!(
            unavailable
                .navigation("tenant_a", "user_a", &context, "role")
                .await
                .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn search_pages_resume_across_sources_and_reauthorize() -> Result<()>
    {
        let allowed = service(AuthorizationDecision::Allow);
        let context = QueryContext::default();
        let first = allowed
            .global_search_page(
                "tenant_a", "user_a", &context, "alpha", 1, None,
            )
            .await?;
        ensure!(first.items.len() == 1);
        ensure!(matches!(
            first.items.first(),
            Some(GlobalSearchHit::EntityState { .. })
        ));
        let cursor =
            first.after.as_deref().context("Missing next search page")?;
        let decoded: serde_json::Value =
            serde_json::from_slice(&URL_SAFE_NO_PAD.decode(cursor)?)?;
        assert_eq!(decoded.get("phase"), Some(&serde_json::json!(1)));
        let invalid = serde_json::json!({
            "scope": decoded.get("scope").context("Missing cursor scope")?,
            "phase": 3,
            "offset": 0,
        });
        assert!(serde_json::from_value::<SearchCursor>(invalid).is_err());
        let second = allowed
            .global_search_page(
                "tenant_a",
                "user_a",
                &context,
                "alpha",
                1,
                Some(cursor),
            )
            .await?;
        ensure!(matches!(
            second.items.first(),
            Some(GlobalSearchHit::Event { .. })
        ));
        let third = allowed
            .global_search_page(
                "tenant_a",
                "user_a",
                &context,
                "alpha",
                1,
                second.after.as_deref(),
            )
            .await?;
        ensure!(matches!(
            third.items.first(),
            Some(GlobalSearchHit::Embedding { .. })
        ));
        ensure!(third.after.is_none());
        ensure!(
            allowed
                .global_search_page(
                    "tenant_a",
                    "other",
                    &context,
                    "alpha",
                    1,
                    Some(cursor)
                )
                .await
                .is_err()
        );
        ensure!(
            allowed
                .global_search_page(
                    "tenant_a",
                    "user_a",
                    &context,
                    "changed",
                    1,
                    Some(cursor)
                )
                .await
                .is_err()
        );
        let denied = service(AuthorizationDecision::Deny)
            .global_search_page(
                "tenant_a",
                "user_a",
                &context,
                "alpha",
                1,
                Some(cursor),
            )
            .await?;
        ensure!(denied.items.is_empty());
        ensure!(denied.after.is_none());
        Ok(())
    }

    #[test]
    fn parse_global_query_extracts_tokens_conservatively() {
        let p = parse_global_query(
            "entity_id:e1 event:trigger modality:vision hello world",
        );
        assert_eq!(p.entity_id, Some("e1"));
        assert_eq!(p.event_type, Some("trigger"));
        assert_eq!(p.modality, Some("vision"));
        assert_eq!(p.free_text, "hello world");
    }

    #[test]
    fn parse_global_query_plain_text() {
        let p = parse_global_query("hello");
        assert_eq!(p.free_text, "hello");
        assert_eq!(p.entity_id, None);
    }

    #[test]
    fn structured_search_requires_a_retrieval_constraint() {
        assert!(StructuredSearchQuery::default().normalized().is_err());
        assert!(
            StructuredSearchQuery {
                modality: Some("vision"),
                ..StructuredSearchQuery::default()
            }
            .normalized()
            .is_err()
        );
        let query = StructuredSearchQuery {
            entity_id: Some(" entity-1 "),
            ..StructuredSearchQuery::default()
        }
        .normalized();
        assert!(matches!(
            query,
            Ok(StructuredSearchQuery {
                entity_id: Some("entity-1"),
                ..
            })
        ));
    }

    #[test]
    fn token_only_global_query_does_not_embed_filter_syntax() {
        let parsed = parse_global_query("event:trigger modality:vision");
        assert_eq!(parsed.free_text, "");
        assert_eq!(parsed.event_type, Some("trigger"));
        assert_eq!(parsed.modality, Some("vision"));
    }

    #[test]
    fn parse_global_query_removes_filters_after_free_text() {
        let p = parse_global_query(
            "hello world entity_id:e1 event:trigger modality:vision",
        );
        assert_eq!(p.entity_id, Some("e1"));
        assert_eq!(p.event_type, Some("trigger"));
        assert_eq!(p.modality, Some("vision"));
        assert_eq!(p.free_text, "hello world");
    }

    #[tokio::test]
    async fn structured_and_explicit_search_filter_every_result() -> Result<()>
    {
        let context = QueryContext::default();
        let allowed = service(AuthorizationDecision::Allow);
        let hits = allowed
            .structured_search(
                "tenant_a",
                "user_a",
                &context,
                StructuredSearchQuery {
                    text: Some("alpha"),
                    ..StructuredSearchQuery::default()
                },
                10,
            )
            .await?;
        ensure!(hits.len() == 3);
        let embeddings = allowed
            .search_embeddings_explicit(
                "tenant_a",
                "user_a",
                &context,
                "alpha",
                Some("text"),
                10,
            )
            .await?;
        ensure!(matches!(embeddings.as_slice(), [embedding]
                if embedding.metadata == serde_json::json!({"source": "verified", "event_id": "event-1"})));

        let events = allowed
            .search_events_explicit(
                "tenant_a",
                "user_a",
                &context,
                Some("changed"),
                None,
                10,
            )
            .await?;
        ensure!(matches!(events.as_slice(), [event]
                if event.properties == serde_json::json!({"value": 2})));

        let denied = service(AuthorizationDecision::Deny);
        ensure!(
            denied
                .global_search("tenant_a", "user_a", &context, "alpha", 10)
                .await?
                .is_empty()
        );
        let unavailable = service(AuthorizationDecision::Fail);
        ensure!(
            unavailable
                .global_search("tenant_a", "user_a", &context, "alpha", 10)
                .await
                .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn shared_entity_visibility_never_exposes_foreign_event_evidence()
    -> Result<()> {
        let service = SearchService::new(
            Arc::new(MemoryStates),
            Arc::new(MemorySearch),
            Arc::new(MemoryEmbedding),
            Arc::new(EntityOnlyAuthorization),
        );
        let context = QueryContext::default();
        let hits = service
            .structured_search(
                "tenant_a",
                "steward",
                &context,
                StructuredSearchQuery {
                    text: Some("alpha"),
                    ..StructuredSearchQuery::default()
                },
                10,
            )
            .await?;
        ensure!(hits.is_empty(), "foreign event evidence leaked in search");
        ensure!(
            service
                .search_embeddings_explicit(
                    "tenant_a", "steward", &context, "alpha", None, 10,
                )
                .await?
                .is_empty()
        );
        Ok(())
    }
}
