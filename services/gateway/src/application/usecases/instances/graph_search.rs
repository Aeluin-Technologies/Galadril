//! Short-lived embeddings of the exact Gateway-admitted graph. Scribe sees
//! either a question or a batch of synthetic labels, never the source
//! instances.

use std::collections::BTreeSet;
use std::sync::{Arc, Weak};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;
use serde_json::{Value, json};

use super::ranking::{Ballot, distance, labels};
use super::service::{Installation, InstanceService, Session};
use crate::application::ports::conversation_agent::{
    ConversationAgent, DocumentOperation,
};
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingProfiles, EmbeddingUse,
};
use crate::application::usecases::embedding::verify_response;
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;
use crate::domain::profiled_embedding::ProfiledEmbedding;

pub(super) struct GraphRuntime {
    registry: Arc<dyn EmbeddingProfiles>,
    agent: Weak<dyn ConversationAgent>,
}

fn supports_labels(profile: &EmbeddingProfile) -> bool {
    profile.dimension() == 1024 &&
        [profile.query(), profile.index()].iter().all(|encoder| {
            encoder.modalities().iter().any(|mode| mode == "text")
        })
}

impl InstanceService {
    pub(crate) fn with_embeddings(
        mut self,
        registry: Arc<dyn EmbeddingProfiles>,
        agent: Weak<dyn ConversationAgent>,
    ) -> Self {
        self.embeddings = Some(GraphRuntime { registry, agent });
        self
    }

    fn graph_runtime(&self) -> Result<&GraphRuntime> {
        self.embeddings
            .as_ref()
            .context("Graph inference unavailable")
    }

    /// Host selection for a delegated HippoRAG run. Resolve again at each
    /// context read. Preserve the operator's Registry preference order.
    pub(crate) async fn model_embedding_profile(
        &self,
        actor: &Principal<'_>,
        selection: &Installation,
    ) -> Result<EmbeddingProfile> {
        let session = self.session(actor, selection).await?;
        let profile = self
            .graph_runtime()?
            .registry
            .profiles(actor.tenant, EmbeddingUse::Document)
            .await?
            .into_iter()
            .find(|p| supports_labels(p) && p.metric() == "cosine")
            .context("No approved graph profile")?;
        session.recheck_release().await?;
        Ok(profile)
    }
}

impl Session<'_> {
    pub(super) async fn graph_search(
        &self,
        root: &str,
        query: &str,
        space_ids: &[String],
        limit: u16,
    ) -> Result<Value> {
        ensure!(
            !query.trim().is_empty() &&
                query.len() <= 2048 &&
                !query.chars().any(char::is_control) &&
                (1..=2).contains(&space_ids.len()) &&
                space_ids.iter().collect::<BTreeSet<_>>().len() ==
                    space_ids.len(),
            "Invalid graph request"
        );
        tokio::time::timeout(Duration::from_secs(30), async {
            let runtime = self.service.graph_runtime()?;
            let approved = runtime
                .registry
                .profiles(self.actor.tenant, EmbeddingUse::Document)
                .await?;
            let profiles = space_ids
                .iter()
                .map(|id| {
                    approved
                        .iter()
                        .find(|p| p.space_id() == id && supports_labels(p))
                        .context("Unapproved graph space")
                })
                .collect::<Result<Vec<_>>>()?;
            let rows = self.project(root, InstanceOperation::Model).await?;
            let request = GraphRequest {
                session: self,
                runtime,
                root,
                rows: &rows,
                profiles,
            };
            request.rank(query, limit).await
        })
        .await?
    }
}

struct GraphRequest<'a> {
    session: &'a Session<'a>,
    runtime: &'a GraphRuntime,
    root: &'a str,
    rows: &'a [Instance],
    profiles: Vec<&'a EmbeddingProfile>,
}

impl GraphRequest<'_> {
    async fn recheck(&self) -> Result<()> {
        let rows = self
            .session
            .project(self.root, InstanceOperation::Model)
            .await?;
        ensure!(rows == self.rows, "Changed graph scope");
        self.session.recheck_release().await?;
        let approved = self
            .runtime
            .registry
            .profiles(self.session.actor.tenant, EmbeddingUse::Document)
            .await?;
        ensure!(
            self.profiles.iter().all(|p| approved.contains(p)),
            "Graph space revoked"
        );
        Ok(())
    }

    async fn encode(
        &self,
        profile: &EmbeddingProfile,
        texts: &[&str],
        query: bool,
    ) -> Result<Vec<ProfiledEmbedding>> {
        let encoder = if query {
            profile.query()
        } else {
            profile.index()
        };
        let purpose = "document";
        let agent = self
            .runtime
            .agent
            .upgrade()
            .context("Graph inference unavailable")?;
        let payload = json!({
            "texts":texts, "purpose":purpose, "query":query,
            "execution_id":encoder.execution_id()
        });
        self.recheck().await?;
        let response = agent
            .tenant_document_operation(
                self.session.actor.tenant,
                DocumentOperation::Embed,
                payload,
            )
            .await
            .map_err(|_| anyhow::anyhow!("Graph inference unavailable"))?;
        let vectors = verify_response(response, profile, query, texts.len())?;
        self.recheck().await?;
        vectors
            .into_iter()
            .map(|vector| ProfiledEmbedding::new(profile.clone(), vector))
            .collect()
    }

    async fn rank(&self, query: &str, limit: u16) -> Result<Value> {
        let groups: Vec<_> = labels(self.rows)?.into_iter().collect();
        let mut ballot = Ballot::default();
        for profile in &self.profiles {
            let question = self
                .encode(profile, &[query], true)
                .await?
                .pop()
                .context("Missing graph query vector")?;
            let mut candidates = Vec::with_capacity(self.rows.len());
            for batch in groups.chunks(32) {
                let texts: Vec<_> =
                    batch.iter().map(|(text, _)| text.as_str()).collect();
                let vectors = self.encode(profile, &texts, false).await?;
                for ((_, rows), indexed) in batch.iter().zip(vectors) {
                    let metric = distance(&question, &indexed)?;
                    candidates.extend(rows.iter().map(|row| (*row, metric)));
                }
            }
            ballot.add(candidates);
        }
        self.recheck().await?;
        Ok(ballot.hits(limit))
    }
}
