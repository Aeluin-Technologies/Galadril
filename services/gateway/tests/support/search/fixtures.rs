//! Search fixtures keep the inference runtime separate from authorization.
use anyhow::{Result, ensure};

use super::*;
use crate::application::ports::conversation_agent::{
    AgentModelCatalog, AgentRequest, AgentStream, ConversationAgent,
    DocumentOperation,
};
use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::application::ports::entity_state_store::EntityStateRow;
use crate::application::ports::search_store::EmbeddingRow;
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization,
};
use crate::domain::profiled_embedding::ProfiledEmbedding;

enum SearchGrants {
    EntityOnlyAuthorization,
    PublicEvents,
    HideEvent(&'static str),
    WithdrawProfile(std::sync::atomic::AtomicBool),
    OncePerEvent(std::sync::atomic::AtomicBool),
    RevokeOnRank {
        final_event_check: std::sync::atomic::AtomicBool,
        resource: &'static str,
        ranked: Arc<std::sync::atomic::AtomicBool>,
    },
}

use SearchGrants::EntityOnlyAuthorization;

#[async_trait::async_trait]
impl Authorization for SearchGrants {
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
        resource_id: &str,
        _context: Option<&QueryContext>,
    ) -> Result<bool> {
        Ok(match self {
            Self::WithdrawProfile(seen) => {
                if resource_type == "event" {
                    seen.store(true, std::sync::atomic::Ordering::Release);
                }
                resource_type != "tenant" ||
                    !seen.load(std::sync::atomic::Ordering::Acquire)
            },
            Self::EntityOnlyAuthorization => resource_type != "event",
            Self::PublicEvents => {
                resource_type != "event" || resource_id.starts_with("public-")
            },
            Self::HideEvent(id) => {
                resource_type != "event" || resource_id != *id
            },
            Self::OncePerEvent(seen) => {
                resource_type != "event" ||
                    !seen.swap(true, std::sync::atomic::Ordering::Relaxed)
            },
            Self::RevokeOnRank {
                resource,
                ranked,
                final_event_check,
            } => {
                if !ranked.load(std::sync::atomic::Ordering::Acquire) {
                    return Ok(true);
                }
                if resource_type == "event" {
                    final_event_check
                        .store(true, std::sync::atomic::Ordering::Release);
                }
                *resource != resource_id ||
                    (resource_type == "tenant" &&
                        !final_event_check
                            .load(std::sync::atomic::Ordering::Acquire))
            },
        })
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

#[derive(Default)]
struct MemorySearch {
    hidden: usize,
}

impl MemorySearch {
    async fn fetch_evidence(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        after: Option<&crate::domain::evidence::EvidencePosition>,
        limit: usize,
        selected: Option<&[crate::domain::evidence::EvidencePosition]>,
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        ensure!(tenant == "tenant_a");
        Ok({
            let first = crate::domain::evidence::EvidenceRow {
                source_id: "mail-1".into(),
                event_id: "event-1".into(),
                event_time_ms: 2,
                event_time_us: 2000,
                unit_id: "a".repeat(64),
                title: "Correspondence".into(),
                text: "Authorized evidence".into(),
                metadata: serde_json::json!({}),
                facts: vec![],
                score: 0.,
            };
            let rows = if filter.fields().correlation_id.as_deref() ==
                Some("wide")
            {
                let fallback = "é".repeat(256);
                vec![
                    crate::domain::evidence::EvidenceRow {
                        event_id: fallback.clone(),
                        unit_id: fallback.clone(),
                        source_id: fallback,
                        ..first.clone()
                    },
                    crate::domain::evidence::EvidenceRow {
                        event_id: "ê".repeat(256),
                        ..first
                    },
                ]
            } else if query == Some("joint") ||
                filter.fields().correlation_id.as_deref() == Some("pair")
            {
                let other = crate::domain::evidence::EvidenceRow {
                    event_id: "event-2".into(),
                    unit_id: "b".repeat(64),
                    ..first.clone()
                };
                vec![first, other]
            } else {
                vec![first]
            };
            rows.into_iter()
                .filter(|row| {
                    after.is_none_or(|anchor| {
                        (&row.event_id, &row.unit_id) >
                            (&anchor.event, &anchor.unit)
                    })
                })
                .filter(|row| selected.is_none_or(|keys| keys.contains(&crate::domain::evidence::EvidencePosition::scan_past(row))))
                .take(limit)
                .collect()
        })
    }
}

#[async_trait::async_trait]
impl SearchStore for MemorySearch {
    async fn partition_candidates(
        &self,
        tenant: &str,
        pipeline: &str,
        step: &str,
        limit: u8,
    ) -> Result<Vec<(String, Value)>> {
        ensure!(tenant == "tenant_a" && limit == 32);
        Ok(vec![(
            "event-1".to_owned(),
            serde_json::json!({
                "gol_value":{"pipeline_id":pipeline,"step_id":step,"partition_report":"{}"},
                "gol_symbol_key":"test::Report","gol_receipt":"invalid"
            }),
        )])
    }

    async fn has_embeddings(
        &self,
        tenant: &str,
        _: Option<&str>,
        _: &EmbeddingProfile,
    ) -> Result<bool> {
        Ok(tenant == "tenant_a")
    }

    async fn evidence_keys(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        after: Option<&crate::domain::evidence::EvidencePosition>,
        limit: usize,
    ) -> Result<Vec<crate::domain::evidence::EvidencePosition>> {
        let probes = self
            .fetch_evidence(tenant, filter, query, after, limit, None)
            .await?;
        Ok(probes
            .iter()
            .map(crate::domain::evidence::EvidencePosition::scan_past)
            .collect())
    }

    async fn evidence_rows(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        selected: &[crate::domain::evidence::EvidencePosition],
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        ensure!(
            filter.fields().correlation_id.as_deref() !=
                Some("withdraw-before-read"),
            "Revoked selection reached payload storage"
        );
        if selected.is_empty() {
            return Ok(Vec::new());
        }
        anyhow::ensure!(selected.len() <= 50, "Invalid evidence selection");
        self.fetch_evidence(
            tenant,
            filter,
            query,
            None,
            selected.len(),
            Some(selected),
        )
        .await
    }

    async fn search_events(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
    ) -> Result<Vec<EventRow>> {
        self.search_events_page(tenant_id, event_type, text, limit, 0)
            .await
    }

    async fn search_events_page(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        _: Option<&str>,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EventRow>> {
        ensure!(tenant_id == "tenant_a");
        if event_type == Some("projection") {
            return Ok((0..self.hidden)
                .map(|index| format!("private-{index}"))
                .chain(["public-a".to_owned(), "public-b".to_owned()])
                .skip(usize::try_from(offset)?)
                .take(limit)
                .map(|event_id| EventRow {
                    event_id,
                    event_type: "projection".to_owned(),
                    event_time_ms: 2,
                    properties: serde_json::json!({"gol_receipt": "private"}),
                })
                .collect());
        }
        ensure!(offset == 0);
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
        operand: &ProfiledEmbedding,
        _: usize,
    ) -> Result<Vec<EmbeddingRow>> {
        ensure!(tenant_id == "tenant_a");
        ensure!(operand.profile() == fixture()?.space_id());
        Ok(vec![EmbeddingRow {
            profile_id: operand.profile().to_owned(),
            id: Some("embedding-1".to_owned()),
            entity_id: "embedding-entity-1".to_owned(),
            modality: "text".to_owned(),
            created_at_ms: 3,
            metadata: serde_json::json!({"source": "verified", "event_id": "event-1", "gol_state_value": "private"}),
            score: 0.25,
        }])
    }
}

use crate::domain::profiled_embedding::fixture;
struct MemoryEmbedding;

#[async_trait::async_trait]
impl EmbeddingProfiles for MemoryEmbedding {
    async fn profiles(
        &self,
        tenant: &str,
        role: crate::application::ports::embedding_profiles::EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        let _ = role;
        ensure!(tenant == "tenant_a");
        Ok(vec![fixture()?])
    }
}

#[async_trait::async_trait]
impl ConversationAgent for MemoryEmbedding {
    async fn models(&self) -> Result<AgentModelCatalog> {
        bail!("No chat catalog in entity search")
    }

    async fn start(&self, _: AgentRequest<'_>) -> Result<AgentStream> {
        bail!("No generation in entity search")
    }

    async fn document_operation(
        &self,
        op: DocumentOperation,
        request: Value,
    ) -> Result<Value> {
        if matches!(op, DocumentOperation::Rank) {
            ensure!(
                request.get("strategy") ==
                    Some(&serde_json::json!("hipporag2"))
            );
            ensure!(
                request.get("embedding_profile") ==
                    Some(&serde_json::to_value(fixture()?)?)
            );
            return Ok(serde_json::json!({"engine":"hipporag2-official",
                "passages":[{"id":"a".repeat(64),"score":0.5}]}));
        }
        ensure!(matches!(op, DocumentOperation::Embed));
        let text = request
            .pointer("/texts/0")
            .and_then(Value::as_str)
            .context("missing query")?;
        ensure!(!text.trim().is_empty());
        let profile = fixture()?;
        ensure!(
            request ==
                serde_json::json!({"texts":[text],"purpose":"entity","query":true,"execution_id":profile.query().execution_id()})
        );
        Ok(
            serde_json::json!({"profile_id":profile.query().execution_id(),"encoder":profile.query(),"vectors":[vec![0.03125;1024]]}),
        )
    }
}

fn with_auth(authorization: Arc<dyn Authorization>) -> SearchService {
    static AGENT: std::sync::LazyLock<Arc<dyn ConversationAgent>> =
        std::sync::LazyLock::new(|| Arc::new(MemoryEmbedding));
    let search = SearchService::new(
        Arc::new(MemoryStates),
        Arc::new(MemorySearch::default()),
        Arc::new(MemoryEmbedding),
        authorization,
    );
    assert!(search.set_evidence_runtime(Arc::downgrade(&AGENT)).is_ok());
    search
}

fn service(decision: AuthorizationDecision) -> SearchService {
    with_auth(TestAuthorization::new(decision))
}

mod authorization;
mod embeddings;
mod pagination;
mod validation;
