//! Outbound port for cross-domain search (states, events, embeddings).

use anyhow::Result;
use serde_json::Value;

use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::domain::profiled_embedding::ProfiledEmbedding;

/// Maximum visible hits in an external request.
pub(crate) const HARD_LIMIT: usize = 50;
/// Shared per-request candidate budget across all sources.
pub(crate) const SEARCH_SCAN_LIMIT: usize = 1024;

/// Clamp direct reads and visible result pages independently of scan depth.
pub(crate) fn clamp_limit(limit: usize) -> usize {
    limit.clamp(1, HARD_LIMIT)
}

/// Internal pages must admit the overflow witness. Clamping to the public
/// page size can falsely report exhaustion after a denied prefix.
pub(crate) fn scan_limit(limit: usize) -> Result<i64> {
    Ok(i64::try_from(limit.clamp(1, SEARCH_SCAN_LIMIT + 1))?)
}

/// Top-level worker fields excluded both from public text matching and
/// from the generic graph and search projections. Receipt verification
/// reads the original evidence through a separate authenticated path.
pub(crate) const PRIVATE_WORKER_FIELDS: &[&str] = &[
    "gol_receipt",
    "gol_state_receipt",
    "gol_instance_id",
    "gol_state_id",
    "gol_value",
    "gol_state_value",
];

#[derive(Debug, Clone, PartialEq)]
pub struct EventRow {
    pub event_id: String,
    pub event_type: String,
    pub event_time_ms: i64,
    pub properties: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub struct EmbeddingRow {
    pub id: Option<String>,
    pub entity_id: String,
    pub modality: String,
    pub created_at_ms: i64,
    pub metadata: Value,
    pub profile_id: String,
    /// Distance within this profile only. Lower is closer.
    pub score: f32,
}

/// Tenant-local candidates. Only the signed value may become model input.
pub struct StoredObservation {
    pub event: String,
    pub entity: Option<String>,
    pub state_type: Option<String>,
    pub time_us: i64,
    pub properties: Value,
}

/// Events use event IDs. Historical states use entity IDs.
#[derive(Clone, Copy)]
pub enum ObservationKind {
    Events,
    History,
}

#[async_trait::async_trait]
pub trait SearchStore: Send + Sync {
    /// Locate a specific report candidate before receipt verification.
    ///
    /// # Errors
    /// Fails for unavailable storage.
    async fn stored_run(
        &self,
        _tenant: &str,
        _pipeline: &str,
        _step: &str,
        _run: &str,
    ) -> Result<Vec<(String, Value)>> {
        anyhow::bail!("Partition storage unavailable")
    }

    /// Read bounded signed observations in a half-open interval.
    ///
    /// # Errors
    /// Fails for unavailable storage or invalid coordinates.
    async fn observations(
        &self,
        _tenant: &str,
        _kind: ObservationKind,
        _ids: &[String],
        _start_ms: i64,
        _end_ms: i64,
    ) -> Result<Vec<StoredObservation>> {
        anyhow::bail!("Observation storage unavailable")
    }

    /// Return a bounded set of event candidates for authorization.
    ///
    /// # Errors
    /// Fails if tenant-scoped storage is unavailable.
    async fn partition_candidates(
        &self,
        _tenant: &str,
        _pipeline: &str,
        _step: &str,
        _limit: u8,
    ) -> Result<Vec<(String, Value)>> {
        anyhow::bail!("Partition storage unavailable")
    }

    /// Skip inference when the tenant has no searchable vector for this
    /// modality.
    async fn has_embeddings(
        &self,
        tenant: &str,
        modality: Option<&str>,
        profile: &EmbeddingProfile,
    ) -> Result<bool>;

    /// Probe matching private identities in chronological order. Validate
    /// any supplied public anchor before returning the exclusive suffix.
    async fn evidence_keys(
        &self,
        _tenant: &str,
        _filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        _query: Option<&str>,
        _after: Option<&crate::domain::evidence::EvidencePosition>,
        _limit: usize,
    ) -> Result<Vec<crate::domain::evidence::EvidencePosition>> {
        anyhow::bail!("Pipeline evidence is unavailable")
    }

    /// Materialize only the selected keys. Callers must verify the exact
    /// sequence and current grants before releasing any result.
    async fn evidence_rows(
        &self,
        _tenant: &str,
        _filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        _query: Option<&str>,
        _selected: &[crate::domain::evidence::EvidencePosition],
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        anyhow::bail!("Pipeline evidence is unavailable")
    }

    /// Exercise both storage phases with an unrestricted test principal.
    #[cfg(test)]
    async fn evidence_page(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        after: Option<&crate::domain::evidence::EvidencePosition>,
        limit: usize,
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        let keys = self
            .evidence_keys(tenant, filter, query, after, limit)
            .await?;
        self.evidence_rows(tenant, filter, query, &keys).await
    }

    /// Match and return the same public projection, including the bounded
    /// source metadata allowlist. Reject unsupported continuations.
    async fn search_events_page(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EventRow>> {
        anyhow::ensure!(offset == 0, "Event pagination is unavailable");
        self.search_events(tenant_id, event_type, text, limit).await
    }

    /// Loads one bounded continuation of nearest tenant embeddings.
    async fn search_embeddings_page(
        &self,
        tenant_id: &str,
        modality: Option<&str>,
        embedding: &ProfiledEmbedding,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EmbeddingRow>> {
        anyhow::ensure!(offset == 0, "Embedding pagination is unavailable");
        self.search_embeddings_top_k(tenant_id, modality, embedding, limit)
            .await
    }

    /// Searches tenant event evidence using structured optional constraints.
    async fn search_events(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
    ) -> Result<Vec<EventRow>>;

    /// Finds bounded tenant embeddings nearest to a precomputed vector.
    async fn search_embeddings_top_k(
        &self,
        tenant_id: &str,
        modality: Option<&str>,
        embedding: &ProfiledEmbedding,
        k: usize,
    ) -> Result<Vec<EmbeddingRow>>;
}
