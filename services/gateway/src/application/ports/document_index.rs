//! Canonical document evidence is independent of conversation and ESKG
//! storage.

use std::collections::HashSet;

use anyhow::Result;
use serde::{Deserialize, Serialize};

use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::domain::document_retrieval::{
    Feature, IndexStage, SearchHit, SearchInput, Unit,
};
use crate::domain::pengolo::Record;

#[derive(Debug, Clone)]
pub struct IndexJob {
    pub source_id: String,
    pub checksum: String,
    pub lease: String,
    pub revision: String,
    pub completed: HashSet<String>,
    /// Ordered Registry spaces proven complete for the checkpointed units.
    pub profiles: Vec<String>,
    pub units: Option<Vec<Unit>>,
    pub file: Record,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FactHit {
    pub passage_id: String,
    pub ordinal: i32,
    pub fact: crate::domain::document_retrieval::Fact,
    pub similarity: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GraphLink {
    pub passage_id: String,
    pub entity_id: String,
    pub event_id: String,
    #[serde(skip_serializing)]
    pub state_type: Option<String>,
}

pub struct Candidates {
    pub hits: Vec<SearchHit>,
    pub lexical: Vec<String>,
    pub dense: Vec<String>,
    pub facts: Vec<FactHit>,
    pub lexical_backend: String,
}

#[derive(Clone, Copy)]
pub struct IndexScope<'a> {
    pub upload_pin: &'a str,
    pub tenant: &'a str,
    pub owner: &'a str,
    pub input: &'a SearchInput,
}

#[async_trait::async_trait]
pub trait DocumentIndex: Send + Sync {
    /// Publishes bounded stage estimates only while the source lease is live.
    async fn progress(
        &self,
        tenant: &str,
        job: &IndexJob,
        stage: IndexStage,
        percent: u8,
    ) -> Result<()>;
    /// Expands the authorized graph seeds within the same live document scope.
    async fn graph_expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[GraphLink],
    ) -> Result<Vec<SearchHit>>;
    /// Returns live graph links for the requested passages in this scope.
    ///
    /// The caller still authorizes each entity and its originating event under
    /// the attached state policy before exposing or ranking its evidence.
    async fn graph_links(
        &self,
        scope: IndexScope<'_>,
        units: &[String],
    ) -> Result<Vec<GraphLink>>;
    async fn enqueue(&self, tenant: &str, source: &str) -> Result<()>;
    async fn tenants_with_work(&self) -> Result<Vec<String>>;
    async fn claim(&self, tenant: &str) -> Result<Option<IndexJob>>;
    async fn renew(&self, tenant: &str, job: &IndexJob) -> Result<()>;
    async fn expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[FactHit],
    ) -> Result<Vec<SearchHit>>;
    async fn stage(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        features: &[Feature],
        profile: Option<&EmbeddingProfile>,
    ) -> Result<()>;
    async fn checkpoint(
        &self,
        tenant: &str,
        job: &IndexJob,
        warnings: &[String],
    ) -> Result<()>;
    /// Marks only fully extracted and embedded evidence as reusable on retry.
    async fn complete(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        profiles: &[EmbeddingProfile],
    ) -> Result<()>;
    async fn publish(
        &self,
        tenant: &str,
        job: &IndexJob,
        profile: Option<&str>,
        warnings: &[String],
    ) -> Result<()>;
    async fn fail(
        &self,
        tenant: &str,
        job: &IndexJob,
        code: &str,
    ) -> Result<()>;
    /// Returns candidates belonging to the authorized and live document scope.
    ///
    /// Callers may submit a bounded prefix for optional ranking and retain
    /// the rest for first-stage fallback.
    async fn candidates(
        &self,
        scope: IndexScope<'_>,
        vector: Option<&[f32]>,
        profile: Option<&EmbeddingProfile>,
    ) -> Result<Candidates>;
}
