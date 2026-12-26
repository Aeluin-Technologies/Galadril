//! Bounded state and event selection with live per-hit authorization.

use std::hash::{Hash, Hasher};
use std::sync::{Arc, OnceLock, Weak};

use anyhow::{Context, Result, bail};
use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::application::ports::embedding_profiles::EmbeddingProfiles;
use crate::application::ports::entity_state_store::EntityStateStore;
use crate::application::ports::search_store::{EventRow, SearchStore};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::gol::redact_worker_provenance;

pub(super) const HARD_LIMIT: usize = 50;
const SEARCH_BATCH: usize = 32;
const SEARCH_SCAN_LIMIT: usize = 1024;

/// Traversal order is encoded numerically in continuation tokens.
#[derive(Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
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
    // Replayed only after authorization. Never serialize a storage position.
    prefix: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    profile: Option<String>,
}

/// Only a paginated search looks ahead for another authorized row.
#[derive(Clone, Copy)]
enum SearchWindow<'a> {
    Page(Option<&'a str>),
    First,
    Events,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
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
        profile_id: String,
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
        let Some(relative_start) =
            out.free_text.get(cursor..).and_then(|tail| tail.find(part))
        else {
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
                out.free_text.get(free_start..filter_start)
            },
            _ => out.free_text.get(free_start..),
        }
        .map_or(out.free_text, str::trim);
    } else if first_filter_start.is_some() {
        out.free_text = "";
    }

    out
}

/// One requested vector space. Omitting the selector uses the first active
/// compatible space with indexed observations in the tenant.
pub struct EmbeddingSearch<'a> {
    pub text: &'a str,
    pub modality: Option<&'a str>,
    pub space_id: Option<&'a str>,
    pub limit: usize,
}

pub struct SearchService {
    pub(super) profiles: Arc<dyn EmbeddingProfiles>,
    states: Arc<dyn EntityStateStore>,
    pub(in crate::application::usecases) store: Arc<dyn SearchStore>,
    pub(in crate::application::usecases) auth: Arc<dyn Authorization>,
    pub(in crate::application::usecases) memory: OnceLock<Weak<dyn crate::application::ports::conversation_agent::ConversationAgent>>,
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
        profiles: Arc<dyn EmbeddingProfiles>,
        auth: Arc<dyn Authorization>,
    ) -> Self {
        Self {
            memory: OnceLock::new(),
            states,
            profiles,
            store,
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
        self.search_window(
            tenant,
            user,
            context,
            query,
            limit,
            SearchWindow::Page(after),
        )
        .await
    }

    /// Replay every previously returned row with live authorization across
    /// all sources. A change to that visible prefix requires a restart.
    /// The next row is only a lookahead and may disappear between pages.
    async fn search_window(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        query: StructuredSearchQuery<'_>,
        limit: usize,
        window: SearchWindow<'_>,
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
        let mut cursor = if let SearchWindow::Page(Some(after)) = window {
            anyhow::ensure!(after.len() <= 256, "Invalid search cursor");
            let cursor: SearchCursor =
                serde_json::from_slice(&URL_SAFE_NO_PAD.decode(after)?)?;
            anyhow::ensure!(
                cursor.scope == scope &&
                    cursor
                        .prefix
                        .as_ref()
                        .is_some_and(|value| value.len() == 43) &&
                    matches!(cursor.phase, SearchPhase::Embeddings) ==
                        cursor.profile.is_some(),
                "Invalid search cursor"
            );
            cursor
        } else {
            SearchCursor {
                scope,
                phase: if matches!(window, SearchWindow::Events) {
                    SearchPhase::Events
                } else {
                    SearchPhase::States
                },
                prefix: None,
                profile: None,
            }
        };
        let limit = limit.clamp(1, HARD_LIMIT);
        let mut items = Vec::with_capacity(limit);
        let mut scanned = 0;
        let mut embedding = None;
        let mut pending = cursor.prefix.take();
        // The continuation names the lookahead source. Starting there would
        // skip reauthorization of earlier sources. Keep its profile separate
        // until we reach it, since an earlier source can gain visible rows.
        let resume_phase = cursor.phase;
        let pinned_profile = cursor.profile.take();
        if pending.is_some() {
            cursor.phase = SearchPhase::States;
        }
        let mut source_offset = 0u32;
        let after = 'scan: loop {
            let rows: Vec<GlobalSearchHit> = match cursor.phase {
                SearchPhase::States => {
                    let rows = if let Some(entity) = query.entity_id {
                        self.states
                            .latest_states_page(
                                tenant,
                                entity,
                                SEARCH_BATCH,
                                source_offset,
                            )
                            .await?
                    } else if let Some(text) = query.text {
                        self.states
                            .search_by_name_page(
                                tenant,
                                text,
                                SEARCH_BATCH,
                                source_offset,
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
                            source_offset,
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
                        let Some(value) = self
                            .optional_embedding(
                                tenant,
                                user,
                                context,
                                query.text.context("Missing search text")?,
                                query.modality,
                            )
                            .await
                        else {
                            anyhow::ensure!(
                                pinned_profile.is_none(),
                                "Search profile unavailable"
                            );
                            break None;
                        };
                        anyhow::ensure!(
                            pinned_profile
                                .as_deref()
                                .is_none_or(|pin| pin == value.profile()),
                            "Search profile changed"
                        );
                        cursor.profile = Some(value.profile().to_owned());
                        embedding = Some(value);
                    }
                    self.store
                        .search_embeddings_page(
                            tenant,
                            query.modality,
                            embedding
                                .as_ref()
                                .context("Missing search embedding")?,
                            SEARCH_BATCH,
                            source_offset,
                        )
                        .await?
                        .into_iter()
                        .map(|row| GlobalSearchHit::Embedding {
                            profile_id: row.profile_id,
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
            source_offset = source_offset
                .checked_add(u32::try_from(rows.len())?)
                .context("Search position overflow")?;
            for hit in rows {
                // Incomplete scans must never create a sparse page or a
                // continuation token that discloses an inaccessible row count.
                anyhow::ensure!(
                    scanned < SEARCH_SCAN_LIMIT,
                    "Search scan incomplete"
                );
                scanned += 1;
                if !self.hit_visible(tenant, user, context, &hit).await? {
                    continue;
                }
                if items.len() == limit {
                    break 'scan Some(
                        URL_SAFE_NO_PAD.encode(serde_json::to_vec(&cursor)?),
                    );
                }
                if matches!(window, SearchWindow::Page(_)) {
                    let bytes = serde_json::to_vec(&(&cursor.prefix, &hit))?;
                    cursor.prefix =
                        Some(URL_SAFE_NO_PAD.encode(Sha256::digest(bytes)));
                    if pending.is_some() {
                        if pending == cursor.prefix {
                            pending = None;
                        }
                        continue;
                    }
                }
                items.push(hit);
                if items.len() == limit &&
                    !matches!(window, SearchWindow::Page(_))
                {
                    break 'scan None;
                }
            }
            if exhausted {
                anyhow::ensure!(
                    pending.is_none() || cursor.phase != resume_phase,
                    "Search results changed, restart search"
                );
                if matches!(window, SearchWindow::Events) {
                    break None;
                }
                let Some(next) = cursor.phase.next() else {
                    break None;
                };
                cursor.phase = next;
                source_offset = 0;
            }
        };
        if let Some(operand) = &embedding {
            self.approved(tenant, user, context, operand.contract())
                .await?;
        }
        tracing::debug!(
            returned = items.len(),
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
        Ok(self
            .search_window(
                tenant_id,
                user_id,
                policy_context,
                query,
                limit,
                SearchWindow::First,
            )
            .await?
            .items)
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
        let query = StructuredSearchQuery {
            event_type,
            text,
            ..StructuredSearchQuery::default()
        };
        let page = self
            .search_window(
                tenant_id,
                user_id,
                policy_context,
                query,
                limit,
                SearchWindow::Events,
            )
            .await?;
        page.items
            .into_iter()
            .map(|hit| {
                let GlobalSearchHit::Event {
                    event_id,
                    event_type,
                    event_time_ms,
                    properties,
                } = hit
                else {
                    bail!("Unexpected event search result");
                };
                Ok(EventRow {
                    event_id,
                    event_type,
                    event_time_ms,
                    properties,
                })
            })
            .collect()
    }

    /// Requires evidence provenance to be readable independently of a shared
    /// identity.
    pub(super) async fn evidence_visible(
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
#[path = "../../../../tests/support/search/fixtures.rs"]
mod tests;
