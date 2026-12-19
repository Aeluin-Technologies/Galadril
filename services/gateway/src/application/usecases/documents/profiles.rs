//! Registry decisions are tenant-specific and expire between operations.

use anyhow::{Context, Result, ensure};
use serde_json::json;

use super::DocumentRetrieval;
use crate::application::ports::conversation_agent::DocumentOperation;
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingUse,
};
use crate::application::usecases::embedding::verify_response;

impl DocumentRetrieval {
    /// This index exposes cosine similarity for passages and textual facts.
    pub(super) async fn document_profiles(
        &self,
        tenant: &str,
        image: bool,
    ) -> Result<Vec<EmbeddingProfile>> {
        let mut profiles = self
            .profiles
            .profiles(tenant, EmbeddingUse::Document)
            .await?;
        profiles.retain(|p| {
            p.metric() == "cosine" &&
                p.query().modalities().iter().any(|m| m == "text") &&
                p.index().modalities().iter().any(|m| m == "text") &&
                (!image ||
                    p.index().modalities().iter().any(|m| m == "image"))
        });
        // Preserve the operator's query preference while a second space is
        // backfilled.
        ensure!(profiles.len() <= 16, "Document profile budget exceeded");
        Ok(profiles)
    }

    pub(super) async fn ensure_approved(
        &self,
        tenant: &str,
        profiles: &[EmbeddingProfile],
    ) -> Result<()> {
        if profiles.is_empty() {
            return Ok(());
        }
        let live = self
            .profiles
            .profiles(tenant, EmbeddingUse::Document)
            .await?;
        ensure!(
            profiles.iter().all(|p| live.contains(p)),
            "Embedding approval changed"
        );
        Ok(())
    }

    pub(super) async fn embeddings(
        &self,
        tenant: &str,
        profile: &EmbeddingProfile,
        texts: Vec<&str>,
        query: bool,
        images: Vec<Option<&str>>,
    ) -> Result<Vec<Vec<f32>>> {
        let encoder = if query {
            profile.query()
        } else {
            profile.index()
        };
        self.ensure_approved(tenant, std::slice::from_ref(profile))
            .await?;
        let payload = json!({
            "purpose": "document",
            "texts": texts,
            "images": images,
            "query": query,
            "execution_id": encoder.execution_id(),
        });
        let response = self
            .agent
            .tenant_document_operation(
                tenant,
                DocumentOperation::Embed,
                payload,
            )
            .await?;
        let vectors = verify_response(response, profile, query, texts.len())?;
        self.ensure_approved(tenant, std::slice::from_ref(profile))
            .await?;
        Ok(vectors)
    }

    /// A search uses exactly one space, even with multiple active profiles.
    pub(super) async fn query_embedding(
        &self,
        tenant: &str,
        query: &str,
        selector: Option<&str>,
    ) -> Result<(EmbeddingProfile, Vec<f32>)> {
        let profile = self
            .document_profiles(tenant, false)
            .await?
            .into_iter()
            .find(|p| selector.is_none_or(|id| id == p.space_id()))
            .context("No approved document profile")?;
        let vector = self
            .embeddings(tenant, &profile, vec![query], true, Vec::new())
            .await?
            .pop()
            .context("Missing query vector")?;
        Ok((profile, vector))
    }
}
