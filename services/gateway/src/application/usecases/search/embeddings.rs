//! Resolve one live Registry space and admit each scored observation.

use std::sync::Weak;

use anyhow::{Context, Result, bail};

use super::service::{
    EmbeddingSearch, GlobalSearchHit, HARD_LIMIT, SearchService,
};
use crate::application::ports::conversation_agent::DocumentOperation;
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingUse,
};
use crate::application::ports::search_store::EmbeddingRow;
use crate::application::usecases::authorization::{Permission, QueryContext};
use crate::application::usecases::embedding::verify_response;
use crate::application::usecases::gol::redact_worker_provenance;
use crate::domain::profiled_embedding::ProfiledEmbedding;

impl SearchService {
    async fn may_query(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
    ) -> Result<bool> {
        self.auth
            .is_authorized(
                user,
                tenant,
                Permission::View,
                "tenant",
                tenant,
                Some(context),
            )
            .await
    }

    /// Select only text-compatible pairs for request-local passage graphs.
    pub(in crate::application::usecases) async fn evidence_profile(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
    ) -> Result<Option<EmbeddingProfile>> {
        if !self.may_query(tenant, user, context).await? {
            return Ok(None);
        }
        Ok(self
            .profiles
            .profiles(tenant, EmbeddingUse::Document)
            .await?
            .into_iter()
            .find(|p| {
                p.metric() == "cosine" &&
                    [p.index(), p.query()].iter().all(|encoder| {
                        encoder.modalities().iter().any(|mode| mode == "text")
                    })
            }))
    }

    pub(in crate::application::usecases) async fn approved(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        profile: &EmbeddingProfile,
    ) -> Result<()> {
        self.approved_for(tenant, user, context, profile, EmbeddingUse::Entity)
            .await
    }

    pub(in crate::application::usecases) async fn approved_for(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        profile: &EmbeddingProfile,
        role: EmbeddingUse,
    ) -> Result<()> {
        anyhow::ensure!(
            self.may_query(tenant, user, context).await? &&
                self.profiles
                    .profiles(tenant, role)
                    .await?
                    .contains(profile),
            "Embedding approval changed"
        );
        Ok(())
    }

    /// The request only narrows the approved spaces. Ranking within one
    /// profile preserves the metric without calibrating unrelated distances.
    async fn select_profile(
        &self,
        tenant: &str,
        modality: Option<&str>,
        requested: Option<&str>,
    ) -> Result<Option<EmbeddingProfile>> {
        let profiles =
            self.profiles.profiles(tenant, EmbeddingUse::Entity).await?;
        for profile in profiles {
            if requested.is_some_and(|id| id != profile.space_id()) ||
                profile.dimension() != 1024 ||
                modality.is_some_and(|mode| {
                    !profile.index().modalities().iter().any(|m| m == mode)
                }) ||
                !profile
                    .query()
                    .modalities()
                    .iter()
                    .any(|mode| mode == "text")
            {
                continue;
            }
            if self
                .store
                .has_embeddings(tenant, modality, &profile)
                .await?
            {
                return Ok(Some(profile));
            }
        }
        Ok(None)
    }

    /// Only send the caller's text to the configured private inference
    /// service.
    async fn embed_query(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        text: &str,
        modality: Option<&str>,
        requested: Option<&str>,
    ) -> Result<Option<ProfiledEmbedding>> {
        anyhow::ensure!(
            !text.trim().is_empty() &&
                text.len() <= 4096 &&
                !text.chars().any(char::is_control) &&
                modality.is_none_or(
                    |m| m.len() <= 256 && !m.chars().any(char::is_control)
                ) &&
                requested.is_none_or(|s| s.len() == 64 &&
                    s.bytes()
                        .all(|b| matches!(b,b'0'..=b'9'|b'a'..=b'f'))),
            "Invalid embedding search"
        );
        if !self.may_query(tenant, user, context).await? {
            return Ok(None);
        }
        let Some(profile) =
            self.select_profile(tenant, modality, requested).await?
        else {
            return Ok(None);
        };
        let agent = self
            .memory
            .get()
            .and_then(Weak::upgrade)
            .context("Entity inference unavailable")?;
        let payload = serde_json::json!({"texts":[text], "query":true, "purpose":"entity","execution_id":profile.query().execution_id()});
        let response = agent
            .tenant_document_operation(
                tenant,
                DocumentOperation::Embed,
                payload,
            )
            .await
            .map_err(|_| anyhow::anyhow!("Entity inference unavailable"))?;
        let vector = verify_response(response, &profile, true, 1)?
            .pop()
            .context("Missing entity vector")?;
        self.approved(tenant, user, context, &profile).await?;
        ProfiledEmbedding::new(profile, vector).map(Some)
    }

    /// A failed optional semantic phase must never invent a similarity score.
    pub(super) async fn optional_embedding(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        text: &str,
        modality: Option<&str>,
    ) -> Option<ProfiledEmbedding> {
        match self
            .embed_query(tenant, user, context, text, modality, None)
            .await
        {
            Ok(value) => value,
            Err(_) => {
                tracing::warn!(
                    event.name = "search.entity_embedding.unavailable"
                );
                None
            },
        }
    }

    /// Appends embedding hits only after per-entity authorization succeeds.
    pub(super) async fn push_authorized_embeddings(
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
                    profile_id: r.profile_id,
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
        request: EmbeddingSearch<'_>,
    ) -> Result<Vec<EmbeddingRow>> {
        let EmbeddingSearch {
            text,
            modality,
            space_id,
            limit,
        } = request;
        let k = limit.clamp(1, HARD_LIMIT);
        let q = text.trim();
        if q.is_empty() {
            bail!("query_text is empty");
        }

        let Some(emb) = self
            .embed_query(
                tenant_id,
                user_id,
                policy_context,
                q,
                modality,
                space_id,
            )
            .await?
        else {
            return Ok(Vec::new());
        };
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

        self.approved(tenant_id, user_id, policy_context, emb.contract())
            .await?;
        Ok(out)
    }
}
