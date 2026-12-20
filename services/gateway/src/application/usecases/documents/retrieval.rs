//! Retrieval ranks derived evidence while the workspace owns authorization.

use std::collections::{HashMap, HashSet};
use std::future::Future;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use futures::StreamExt as _;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::application::ports::conversation_agent::{
    ConversationAgent, DocumentOperation,
};
use crate::application::ports::document_index::{
    Candidates, DocumentIndex, FactHit, GraphLink, IndexJob, IndexScope,
};
use crate::application::ports::embedding_profiles::{
    EmbeddingProfile, EmbeddingProfiles,
};
use crate::application::ports::iam_store::IamStore;
use crate::application::ports::pengolo_store::{PengoloObjects, PengoloStore};
use crate::application::ports::upload_policy::{DocumentClaim, UploadPolicy};
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};
use crate::application::usecases::pengolo::{
    project_privacy, visible_project,
};
use crate::domain::document_retrieval::{
    Feature, GraphReference, IndexStage, SearchHit, SearchInput, SearchMode,
    SearchPage, Unit, validate_extracted_facts,
};

const MAX_INDEX_WARNINGS: usize = 8;
const MAX_RANK_PASSAGES: usize = 256;
const EXTRACTION_UNAVAILABLE: &str = "extraction_unavailable";
const GRAPH_EXTRACTION_UNAUTHORIZED: &str = "graph_extraction_unauthorized";

/// Keeps the persistence signals for retry or denial within the warning
/// budget.
fn bound_index_warnings(warnings: &mut Vec<String>) {
    if warnings.len() <= MAX_INDEX_WARNINGS {
        return;
    }

    let mut transitions = Vec::new();
    for warning in warnings.extract_if(.., |warning| {
        matches!(
            warning.as_str(),
            "embeddings_unavailable" |
                EXTRACTION_UNAVAILABLE |
                "graph_extraction_unavailable" |
                GRAPH_EXTRACTION_UNAUTHORIZED
        )
    }) {
        if !transitions.contains(&warning) {
            transitions.push(warning);
        }
    }

    warnings.truncate(MAX_INDEX_WARNINGS - transitions.len());
    warnings.extend(transitions);
}

/// Carries extraction failure into the index publication's retry decision.
fn record_extraction_unavailable(warnings: &mut Vec<String>) {
    if !warnings
        .iter()
        .any(|warning| warning == EXTRACTION_UNAVAILABLE)
    {
        warnings.push(EXTRACTION_UNAVAILABLE.into());
    }
}

/// An image enriches its passage, while the following slots embed text facts.
fn image_slots(fact_count: usize, image: Option<&str>) -> Vec<Option<&str>> {
    match image {
        Some(image) => std::iter::once(Some(image))
            .chain(std::iter::repeat_n(None, fact_count))
            .collect(),
        None => Vec::new(),
    }
}

/// A changed space set invalidates this checkpoint, not the live source.
#[derive(Debug)]
struct ProfileChange;

impl std::fmt::Display for ProfileChange {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Embedding profile changed during indexing")
    }
}

struct Projects {
    store: Arc<dyn PengoloStore>,
    iam: Arc<dyn IamStore>,
}

pub struct DocumentRetrieval {
    projects: Option<Projects>,
    upload_policy: Arc<dyn UploadPolicy>,
    lexical_only: bool,
    /// Index owned by this service and borrowed for scheduling and retrieval.
    pub index: Box<dyn DocumentIndex>,
    pub(super) agent: Arc<dyn ConversationAgent>,
    pub(super) profiles: Arc<dyn EmbeddingProfiles>,
    objects: Arc<dyn PengoloObjects>,
    authorization: Arc<dyn Authorization>,
}

/// Keeps polling indexing transactions while renewal waits for their locks.
async fn with_lease_renewal<T, F, R>(
    operation: impl Future<Output = Result<T>>,
    mut renew: F,
) -> Result<T>
where
    F: FnMut() -> R,
    R: Future<Output = Result<()>>,
{
    let mut heartbeat =
        tokio::time::interval(std::time::Duration::from_secs(30));
    heartbeat.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let renewal = async {
        loop {
            heartbeat.tick().await;
            if let Err(error) = renew().await {
                break Err(error);
            }
        }
    };
    tokio::select! {
        result = operation => result,
        result = renewal => result,
    }
}

struct PreparedEvidence {
    units: Vec<Unit>,
    warnings: Vec<String>,
    mode: EvidenceMode,
}

/// Private projections and lexical-only deployments never enrich raw inputs.
enum EvidenceMode {
    Lexical,
    Standard { image: Option<String> },
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Parsed {
    parser_revision: String,
    units: Vec<ParsedUnit>,
    warnings: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ParsedUnit {
    ordinal: i32,
    text: String,
    start: i64,
    end: i64,
    page: Option<i32>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Extracted {
    passages: Vec<ExtractedUnit>,
    #[serde(default)]
    warnings: Vec<String>,
}

impl Extracted {
    /// Applies evidence only to the passage that was submitted for extraction.
    /// An incomplete response can supply facts. A missing passage needs a
    /// retry even when the response has no warning.
    fn apply_to(
        self,
        unit: &mut Unit,
        warnings: &mut Vec<String>,
    ) -> Result<bool> {
        ensure!(self.passages.len() <= 1, "Invalid extraction count");
        ensure!(
            self.warnings.len() <= MAX_INDEX_WARNINGS,
            "Extraction warnings exceed limit"
        );
        let extracted = self.passages.into_iter().next();
        let has_passage = extracted.is_some();
        let complete = has_passage &&
            !self.warnings.iter().any(|warning| {
                warning == GRAPH_EXTRACTION_UNAUTHORIZED ||
                    warning.ends_with("_unavailable") ||
                    warning.ends_with("_unconfigured")
            });

        if let Some(extracted) = extracted {
            ensure!(unit.id == extracted.id, "Unknown extraction evidence");
            validate_extracted_facts(&extracted.facts)?;
            unit.facts = extracted.facts;
        }
        for warning in self.warnings {
            if !warnings.contains(&warning) {
                warnings.push(warning);
            }
        }
        if !has_passage {
            record_extraction_unavailable(warnings);
        }
        Ok(complete)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ExtractedUnit {
    id: String,
    facts: Vec<crate::domain::document_retrieval::Fact>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ranked {
    passages: Vec<RankedUnit>,
    warnings: Vec<String>,
    reranker_profile: Option<String>,
    #[serde(default)]
    engine: Option<String>,
}

impl Ranked {
    /// Applies a validated response to the submitted window in ranker order.
    fn apply_to(
        self,
        hits: &mut Vec<SearchHit>,
        warnings: &mut Vec<String>,
    ) -> Result<AppliedRanking> {
        let mut selected = Vec::with_capacity(self.passages.len());
        let mut available: HashMap<_, _> = std::mem::take(hits)
            .into_iter()
            .take(MAX_RANK_PASSAGES)
            .map(|hit| (hit.unit_id.clone(), hit))
            .collect();
        for item in self.passages {
            let mut hit = available
                .remove(&item.id)
                .context("Ranking introduced unknown evidence")?;
            hit.relevance = self.reranker_profile.as_ref().map(|_| item.score);
            hit.graph_score = item.graph_score;
            selected.push(hit);
        }

        *hits = selected;
        warnings.extend(self.warnings);
        Ok(AppliedRanking {
            profile: self.reranker_profile,
            engine: self.engine.unwrap_or_else(|| "legacy".into()),
        })
    }
}

/// Public ranker metadata for either an applied result or first-stage
/// fallback.
struct AppliedRanking {
    profile: Option<String>,
    engine: String,
}

impl AppliedRanking {
    fn first_stage() -> Self {
        Self {
            profile: None,
            engine: "first-stage".into(),
        }
    }
}

/// Authorized graph links and the boundary of the first-stage candidates.
struct SearchGraph<'a> {
    profile: Option<&'a EmbeddingProfile>,
    first_stage_count: usize,
    links: Vec<GraphLink>,
}

impl SearchGraph<'_> {
    fn invalidate(&mut self, hits: &mut Vec<SearchHit>) {
        self.links.clear();
        hits.truncate(self.first_stage_count);
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RankedUnit {
    id: String,
    score: f64,
    graph_score: Option<f64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Recognized {
    indices: Vec<usize>,
    warnings: Vec<String>,
}

impl Recognized {
    /// Resolves bounded and unique indices against the exact submitted facts.
    fn resolve(
        self,
        facts: &[FactHit],
        warnings: &mut Vec<String>,
    ) -> Result<(Vec<usize>, Vec<FactHit>)> {
        ensure!(
            self.indices.len() <= 5 && self.warnings.len() <= 8,
            "Recognition response exceeds budget"
        );

        let mut seen = HashSet::with_capacity(self.indices.len());
        let mut recognized = Vec::with_capacity(self.indices.len());
        let mut seeds = Vec::with_capacity(self.indices.len());
        for index in self.indices {
            let seed = facts
                .get(index)
                .context("Recognition introduced unknown evidence")?;
            if seen.insert(index) {
                recognized.push(index);
                seeds.push(seed.clone());
            }
        }

        warnings.extend(self.warnings);
        Ok((recognized, seeds))
    }
}

fn unit_id(
    source: &str,
    checksum: &str,
    page: i32,
    start: i64,
    text: &str,
) -> String {
    let mut hash = Sha256::new();
    for part in [
        source.as_bytes(),
        checksum.as_bytes(),
        &page.to_le_bytes(),
        &start.to_le_bytes(),
        text.as_bytes(),
    ] {
        hash.update(part.len().to_le_bytes());
        hash.update(part);
    }
    format!("{:x}", hash.finalize())
}

fn fuse(lexical: &[String], dense: &[String]) -> HashMap<String, f64> {
    let mut scores = HashMap::with_capacity(lexical.len() + dense.len());
    for branch in [lexical, dense] {
        let mut seen = HashSet::with_capacity(branch.len());
        for (rank, id) in branch.iter().enumerate() {
            if seen.insert(id) {
                *scores.entry(id.clone()).or_insert(0.) +=
                    1. / (61. + rank as f64);
            }
        }
    }
    scores
}

/// Accepts only evidence from the exact prefix submitted to the ranker.
fn valid_ranking(ranked: &Ranked, hits: &[SearchHit]) -> bool {
    let mut seen = HashSet::with_capacity(ranked.passages.len().min(64));
    ranked.passages.len() <= 64 &&
        ranked.warnings.len() <= 8 &&
        ranked.passages.iter().all(|item| {
            seen.insert(item.id.as_str()) &&
                item.score.is_finite() &&
                (0.0..=1.0).contains(&item.score) &&
                item.graph_score.is_none_or(|score| {
                    score.is_finite() && (0.0..=1.0).contains(&score)
                }) &&
                hits.iter()
                    .take(MAX_RANK_PASSAGES)
                    .any(|hit| hit.unit_id == item.id)
        })
}

async fn authorized_graph_links(
    auth: &dyn Authorization,
    tenant: &str,
    owner: &str,
    context: &QueryContext,
    links: Vec<GraphLink>,
) -> Result<Vec<GraphLink>> {
    let mut visible = Vec::with_capacity(links.len());
    // Passage identity is not a policy input. Reuse decisions only within this
    // call and with identical entity/event/state context, including denials.
    let mut decisions = HashMap::new();
    for link in links {
        let key = (
            link.entity_id.clone(),
            link.event_id.clone(),
            link.state_type.clone(),
        );
        let allowed = if let Some(decision) = decisions.get(&key) {
            *decision
        } else {
            let policy = QueryContext {
                entity_id: Some(link.entity_id.clone()),
                state_type: link.state_type.clone(),
                ..context.clone()
            };
            let allowed = auth
                .is_authorized(
                    owner,
                    tenant,
                    Permission::View,
                    "entity_state",
                    &link.entity_id,
                    Some(&policy),
                )
                .await
                .context(GraphLookupPhase::EntityAuthorization)? &&
                auth.is_authorized(
                    owner,
                    tenant,
                    Permission::View,
                    "event",
                    &link.event_id,
                    Some(&policy),
                )
                .await
                .context(GraphLookupPhase::EventAuthorization)?;
            decisions.insert(key, allowed);
            allowed
        };
        if allowed {
            visible.push(link);
        }
    }
    Ok(visible)
}

/// Names the graph phases that may be reported without raw error messages.
#[derive(Debug)]
enum GraphLookupPhase {
    Seeds,
    Expand,
    ExpandedLinks,
    EntityAuthorization,
    EventAuthorization,
}

impl GraphLookupPhase {
    fn label(&self) -> &'static str {
        match self {
            Self::Seeds => "eskg_seed_links",
            Self::Expand => "eskg_expansion",
            Self::ExpandedLinks => "eskg_expanded_links",
            Self::EntityAuthorization => "eskg_entity_authorization",
            Self::EventAuthorization => "eskg_event_authorization",
        }
    }
}

impl std::fmt::Display for GraphLookupPhase {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(self.label())
    }
}

fn log_graph_lookup_failure(error: &anyhow::Error) {
    let phase = error
        .downcast_ref::<GraphLookupPhase>()
        .map_or("eskg_scope", GraphLookupPhase::label);
    let grpc_code = error.chain().find_map(|cause| match cause
        .downcast_ref::<loth::types::AuthError>(
    ) {
        Some(loth::types::AuthError::SpiceDbStatus { status, .. }) => {
            Some(status.code() as i32)
        },
        _ => None,
    });
    let sql_state = error
        .chain()
        .find_map(|cause| cause.downcast_ref::<sqlx::Error>())
        .and_then(|error| error.as_database_error())
        .and_then(|error| error.code())
        .filter(|code| {
            code.len() == 5 &&
                code.bytes().all(|byte| byte.is_ascii_alphanumeric())
        });
    tracing::warn!(
        event.name = "document.search.eskg_unavailable",
        phase,
        grpc_code,
        sql_state = sql_state.as_deref(),
        "ESKG evidence lookup failed closed"
    );
}

fn graph_scope_matches(original: &[GraphLink], current: &[GraphLink]) -> bool {
    fn identity(link: &GraphLink) -> (&str, &str, &str, Option<&str>) {
        (
            &link.passage_id,
            &link.entity_id,
            &link.event_id,
            link.state_type.as_deref(),
        )
    }

    let current: HashSet<_> = current.iter().map(identity).collect();
    original
        .iter()
        .all(|link| current.contains(&identity(link)))
}

fn extend_graph_view(
    hits: &mut Vec<SearchHit>,
    links: Vec<GraphLink>,
    expanded: Vec<SearchHit>,
    extra_links: Vec<GraphLink>,
) -> Result<Vec<GraphLink>> {
    let entities: HashSet<_> =
        links.iter().map(|link| link.entity_id.as_str()).collect();
    let events: HashSet<_> =
        links.iter().map(|link| link.event_id.as_str()).collect();
    let mut linked: HashSet<_> = extra_links
        .iter()
        .filter(|link| {
            entities.contains(link.entity_id.as_str()) ||
                events.contains(link.event_id.as_str())
        })
        .map(|link| link.passage_id.as_str())
        .collect();
    for hit in hits.iter() {
        linked.remove(hit.unit_id.as_str());
    }

    let added: Vec<_> = expanded
        .into_iter()
        .filter(|hit| linked.remove(hit.unit_id.as_str()))
        .collect();
    ensure!(
        hits.len() + added.len() <= 256,
        "Graph candidate budget exceeded"
    );
    let units: HashSet<_> = hits
        .iter()
        .chain(added.iter())
        .map(|hit| hit.unit_id.as_str())
        .collect();
    let mut view = links;
    for link in extra_links {
        if units.contains(link.passage_id.as_str()) &&
            !view.iter().any(|existing| {
                existing.passage_id == link.passage_id &&
                    existing.entity_id == link.entity_id &&
                    existing.event_id == link.event_id
            })
        {
            ensure!(view.len() < 1024, "Graph link budget exceeded");
            view.push(link);
        }
    }
    hits.extend(added);
    Ok(view)
}

impl DocumentRetrieval {
    pub(crate) fn with_projects(
        mut self,
        store: Arc<dyn PengoloStore>,
        iam: Arc<dyn IamStore>,
    ) -> Self {
        self.projects = Some(Projects { store, iam });
        self
    }

    async fn private_project(
        &self,
        tenant: &str,
        owner: &str,
        project: &str,
        context: &QueryContext,
    ) -> Result<bool> {
        let projects = self
            .projects
            .as_ref()
            .context("Project authorization unavailable")?;
        let source = visible_project(
            projects.store.as_ref(),
            projects.iam.as_ref(),
            tenant,
            owner,
            project,
        )
        .await?;
        ensure!(
            self.authorization
                .is_authorized(
                    owner,
                    tenant,
                    Permission::View,
                    "project",
                    project,
                    Some(context)
                )
                .await?,
            "Project access denied"
        );
        project_privacy(self.agent.as_ref(), &source).await
    }

    /// A queued lease cannot preserve access after the owner loses the source
    /// scope.
    async fn authorize_index(
        &self,
        tenant: &str,
        job: &IndexJob,
    ) -> Result<()> {
        use chrono::Timelike as _;
        let context = QueryContext {
            hour_utc: i64::from(chrono::Utc::now().hour()),
            ..QueryContext::default()
        };
        let data = &job.file.data;
        ensure!(
            self.authorization
                .is_authorized(
                    &job.file.owner_id,
                    tenant,
                    Permission::View,
                    "tenant",
                    tenant,
                    Some(&context)
                )
                .await?,
            "Document indexing access denied"
        );
        if let Some(id) = &job.file.project_id {
            let private = self
                .private_project(tenant, &job.file.owner_id, id, &context)
                .await?;
            ensure!(
                data.get("privateContext").and_then(Value::as_bool) ==
                    Some(private),
                "Project privacy changed"
            );
        }
        let pin = data.get("uploadPolicy").and_then(Value::as_str);
        let pin = pin.context("Document requires verified ingestion")?;
        let text = |field: &str| {
            data.get(field)
                .and_then(Value::as_str)
                .context("Missing admitted document metadata")
        };
        let live = self
            .upload_policy
            .document(
                tenant,
                &job.file.owner_id,
                &context,
                DocumentClaim {
                    scope: if job.file.project_id.is_some() {
                        "project"
                    } else {
                        "library"
                    },
                    name: text("originalName")?,
                    mime: text("mime")?,
                    size: data
                        .get("size")
                        .and_then(Value::as_i64)
                        .context("Missing size")?,
                },
            )
            .await?;
        ensure!(pin == live, "Document ingestion policy changed");
        self.index.renew(tenant, job).await?;
        Ok(())
    }

    async fn graph_view(
        &self,
        scope: IndexScope<'_>,
        context: &QueryContext,
        hits: &mut Vec<SearchHit>,
    ) -> Result<Vec<GraphLink>> {
        let units: Vec<_> = hits
            .iter()
            .take(256)
            .map(|hit| hit.unit_id.clone())
            .collect();
        let links = authorized_graph_links(
            self.authorization.as_ref(),
            scope.tenant,
            scope.owner,
            context,
            self.index
                .graph_links(scope, &units)
                .await
                .context(GraphLookupPhase::Seeds)?,
        )
        .await?;
        if links.is_empty() {
            return Ok(links);
        }
        let expanded = self
            .index
            .graph_expand(scope, &links)
            .await
            .context(GraphLookupPhase::Expand)?;
        let extra_units: Vec<_> =
            expanded.iter().map(|hit| hit.unit_id.clone()).collect();
        let extra_links = authorized_graph_links(
            self.authorization.as_ref(),
            scope.tenant,
            scope.owner,
            context,
            self.index
                .graph_links(scope, &extra_units)
                .await
                .context(GraphLookupPhase::ExpandedLinks)?,
        )
        .await?;
        extend_graph_view(hits, links, expanded, extra_links)
    }

    /// Creates a retrieval service with exclusive ownership of its index.
    pub fn new(
        index: Box<dyn DocumentIndex>,
        agent: Arc<dyn ConversationAgent>,
        objects: Arc<dyn PengoloObjects>,
        authorization: Arc<dyn Authorization>,
        profiles: Arc<dyn EmbeddingProfiles>,
        upload_policy: Arc<dyn UploadPolicy>,
    ) -> Self {
        Self {
            projects: None,
            upload_policy,
            index,
            agent,
            objects,
            authorization,
            profiles,
            lexical_only: false,
        }
    }

    /// Restrict this deployment to lexical parsing and retrieval. A planned
    /// absence of enrichment must never trigger background retry jobs.
    #[must_use]
    pub fn with_lexical_only(mut self, enabled: bool) -> Self {
        self.lexical_only = enabled;
        self
    }

    /// Whether a field transfer must avoid constructing a graph ranker.
    pub(crate) fn lexical_only(&self) -> bool {
        self.lexical_only
    }

    /// Retrieves and ranks evidence within the caller's validated document
    /// scope.
    ///
    /// Ranking failure preserves unranked candidates, including any graph
    /// expansion that still passes revalidation. Changed graph scope removes
    /// the expansion before returning first-stage evidence.
    ///
    /// # Errors
    ///
    /// Returns an error when the index cannot provide candidates or a ranked
    /// selection cannot be applied to those candidates.
    #[tracing::instrument(skip_all)]
    pub async fn search(
        &self,
        tenant: &str,
        owner: &str,
        input: &SearchInput,
        context: &QueryContext,
    ) -> Result<SearchPage> {
        let mut lexical;
        let input = if self.lexical_only {
            lexical = input.clone();
            lexical.restrict_to_lexical();
            &lexical
        } else {
            input
        };
        let parameters = input.parameters();
        let source_scope = if parameters.project_id.is_some() {
            "project"
        } else {
            "library"
        };
        let current_pin = || async {
            if let Some(id) = &parameters.project_id {
                let private =
                    self.private_project(tenant, owner, id, context).await?;
                ensure!(
                    !private ||
                        (parameters.mode == SearchMode::Lexical &&
                            !parameters.include_eskg),
                    "Project privacy changed"
                );
            }
            self.upload_policy
                .read_pin(tenant, owner, context, source_scope)
                .await
        };
        let pin = current_pin().await?;
        ensure!(!pin.is_empty(), "Missing document read authorization");
        let mut warnings = Vec::new();
        let embedding = if parameters.mode == SearchMode::Lexical {
            None
        } else {
            match self
                .query_embedding(
                    tenant,
                    &parameters.query,
                    parameters.embedding_profile.as_deref(),
                )
                .await
            {
                Ok(value) => Some(value),
                Err(_) => {
                    warnings.push("embeddings_unavailable".into());
                    None
                },
            }
        };
        let profile = embedding.as_ref().map(|(p, _)| p);
        let vector = embedding.as_ref().map(|(_, v)| v.as_slice());
        let effective = input.for_index(vector.is_some());
        let scope = IndexScope {
            upload_pin: &pin,
            tenant,
            owner,
            input: &effective,
        };
        let mut candidates =
            self.index.candidates(scope, vector, profile).await?;

        let recognized = if parameters.mode == SearchMode::Hipporag2 &&
            !candidates.facts.is_empty()
        {
            ensure!(current_pin().await? == pin, "Document contract changed");
            self.expand_recognized(scope, &mut candidates, &mut warnings)
                .await
        } else {
            Vec::new()
        };

        let fusion = fuse(&candidates.lexical, &candidates.dense);
        for hit in &mut candidates.hits {
            hit.rank_score = fusion.get(&hit.unit_id).copied().unwrap_or(0.);
        }
        candidates.hits.sort_by(|left, right| {
            right
                .rank_score
                .total_cmp(&left.rank_score)
                .then_with(|| left.unit_id.cmp(&right.unit_id))
        });

        let mut graph = SearchGraph {
            profile,
            first_stage_count: candidates.hits.len(),
            links: Vec::new(),
        };
        if parameters.mode == SearchMode::Hipporag2 && parameters.include_eskg
        {
            match self.graph_view(scope, context, &mut candidates.hits).await {
                Ok(links) => graph.links = links,
                Err(error) => {
                    log_graph_lookup_failure(&error);
                    warnings.push("eskg_links_unavailable".into());
                },
            }
        }

        let ranking = if !candidates.hits.is_empty() &&
            matches!(
                parameters.mode,
                SearchMode::Hybrid | SearchMode::Hipporag2
            ) {
            ensure!(current_pin().await? == pin, "Document contract changed");
            self.rank_candidates(
                scope,
                context,
                &mut candidates,
                &recognized,
                &mut graph,
                &mut warnings,
            )
            .await?
        } else {
            AppliedRanking::first_stage()
        };

        let mut counts = HashMap::<String, usize>::new();
        candidates.hits.retain(|hit| {
            let count = counts.entry(hit.source_id.clone()).or_default();
            *count += 1;
            *count <= 2
        });
        candidates.hits.truncate(parameters.limit);
        for hit in &mut candidates.hits {
            hit.eskg_refs = graph
                .links
                .iter()
                .filter(|link| link.passage_id == hit.unit_id)
                .take(16)
                .map(|link| GraphReference {
                    entity_id: link.entity_id.clone(),
                    event_id: link.event_id.clone(),
                    state_type: link.state_type.clone(),
                })
                .collect();
        }

        if let Some(space) = profile {
            self.ensure_approved(tenant, std::slice::from_ref(space))
                .await?;
        }
        ensure!(current_pin().await? == pin, "Document contract changed");
        Ok(SearchPage {
            hits: candidates.hits,
            warnings,
            lexical_backend: candidates.lexical_backend,
            embedding_profile: profile.map(|p| p.space_id().to_owned()),
            reranker_profile: ranking.profile,
            engine: ranking.engine,
        })
    }

    /// Converts the ranker's recognition response into bounded expansion
    /// seeds.
    async fn expand_recognized(
        &self,
        scope: IndexScope<'_>,
        candidates: &mut Candidates,
        warnings: &mut Vec<String>,
    ) -> Vec<usize> {
        let result = self
            .agent
            .tenant_document_operation(
                scope.tenant,
                DocumentOperation::Recognize,
                json!({
                    "query": scope.input.parameters().query,
                    "facts": candidates.facts,
                }),
            )
            .await
            .and_then(|value| Ok(serde_json::from_value::<Recognized>(value)?))
            .and_then(|selected| {
                selected.resolve(&candidates.facts, warnings)
            });
        let Ok((recognized, seeds)) = result else {
            warnings.push("recognition_unavailable".into());
            return Vec::new();
        };

        match self.index.expand(scope, &seeds).await {
            Ok(expanded) => {
                for hit in expanded {
                    if !candidates
                        .hits
                        .iter()
                        .any(|existing| existing.unit_id == hit.unit_id)
                    {
                        candidates.hits.push(hit);
                    }
                }
            },
            Err(_) => warnings.push("graph_expansion_unavailable".into()),
        }
        recognized
    }

    /// Retains unranked candidates when ranking fails. A changed graph scope
    /// additionally discards the expansion and graph references.
    async fn rank_candidates(
        &self,
        scope: IndexScope<'_>,
        context: &QueryContext,
        candidates: &mut Candidates,
        recognized: &[usize],
        graph: &mut SearchGraph<'_>,
        warnings: &mut Vec<String>,
    ) -> Result<AppliedRanking> {
        let parameters = scope.input.parameters();
        let passages: Vec<_> = candidates
            .hits
            .iter()
            .take(MAX_RANK_PASSAGES)
            .map(|hit| {
                json!({
                    "id": hit.unit_id,
                    "text": hit.text,
                    "dense_score": hit.similarity.unwrap_or(0.),
                    "visual": hit.mime.starts_with("image/"),
                    "facts": hit.facts,
                })
            })
            .collect();
        if let Some(profile) = graph.profile {
            self.ensure_approved(scope.tenant, std::slice::from_ref(profile))
                .await?;
        }
        let strategy = if graph.profile.is_some() &&
            parameters.mode == SearchMode::Hipporag2
        {
            "hipporag2"
        } else {
            "hybrid"
        };
        let ranking = self
            .agent
            .tenant_document_operation(
                scope.tenant,
                DocumentOperation::Rank,
                json!({
                    "query": parameters.query,
                    "passages": passages,
                    "facts": candidates.facts,
                    "strategy": strategy,
                    "embedding_profile":graph.profile,
                    "min_relevance": parameters.min_relevance,
                    "recognized": { "indices": recognized },
                    "eskg_links": graph.links,
                }),
            )
            .await;

        if !graph.links.is_empty() &&
            !self
                .graph_scope_is_current(
                    scope,
                    context,
                    &candidates.hits,
                    &graph.links,
                )
                .await
        {
            graph.invalidate(&mut candidates.hits);
            warnings.push("eskg_scope_changed".into());
            warnings.push("ranking_unavailable".into());
            ensure!(
                parameters.min_relevance <= 0.,
                "Required ranking unavailable"
            );
            return Ok(AppliedRanking::first_stage());
        }

        match ranking
            .and_then(|value| Ok(serde_json::from_value::<Ranked>(value)?))
        {
            Ok(ranked) if valid_ranking(&ranked, &candidates.hits) => {
                ensure!(
                    parameters.min_relevance <= 0. ||
                        (ranked.reranker_profile.is_some() &&
                            ranked
                                .passages
                                .iter()
                                .all(|passage| passage.score >=
                                    parameters.min_relevance)),
                    "Required ranking unavailable"
                );
                ranked.apply_to(&mut candidates.hits, warnings)
            },
            _ => {
                warnings.push("ranking_unavailable".into());
                ensure!(
                    parameters.min_relevance <= 0.,
                    "Required ranking unavailable"
                );
                Ok(AppliedRanking::first_stage())
            },
        }
    }

    /// Checks the exact entity, event and state policy inputs used for
    /// ranking.
    async fn graph_scope_is_current(
        &self,
        scope: IndexScope<'_>,
        context: &QueryContext,
        hits: &[SearchHit],
        original: &[GraphLink],
    ) -> bool {
        let units: Vec<_> =
            hits.iter().map(|hit| hit.unit_id.clone()).collect();
        let current = match self.index.graph_links(scope, &units).await {
            Ok(links) => {
                let result = authorized_graph_links(
                    self.authorization.as_ref(),
                    scope.tenant,
                    scope.owner,
                    context,
                    links,
                )
                .await;
                if result.is_err() {
                    tracing::warn!(
                        event.name = "document.graph.revalidation",
                        failure = "authorization_unavailable"
                    );
                }
                result
            },
            Err(error) => {
                tracing::warn!(
                    event.name = "document.graph.revalidation",
                    failure = "index_unavailable",
                    candidates = units.len()
                );
                Err(error)
            },
        };
        if current
            .as_ref()
            .is_ok_and(|links| graph_scope_matches(original, links))
        {
            return true;
        }

        tracing::warn!(
            event.name = "document.graph.scope_changed",
            original_links = original.len(),
            current_links = current.as_ref().ok().map(Vec::len),
            candidates = units.len()
        );
        false
    }

    async fn source_content(
        &self,
        job: &IndexJob,
    ) -> Result<(Vec<u8>, sha2::digest::Output<Sha256>)> {
        let key = job
            .file
            .data
            .get("key")
            .and_then(Value::as_str)
            .context("Missing source key")?;
        let stored =
            base64::engine::general_purpose::STANDARD.decode(&job.checksum)?;
        ensure!(
            stored.len() == Sha256::output_size(),
            "Invalid source checksum length"
        );

        let mut stream = self.objects.read(key, &job.checksum).await?;
        let mut content = Vec::new();
        let mut digest = Sha256::new();
        while let Some(chunk) = stream.next().await {
            let chunk = chunk?;
            ensure!(
                content.len() + chunk.len() <= 25 * 1024 * 1024,
                "Document indexing size exceeded"
            );
            digest.update(&chunk);
            content.extend_from_slice(&chunk);
        }
        let digest = digest.finalize();
        ensure!(
            stored.as_slice() == digest.as_slice(),
            "Source checksum mismatch"
        );
        Ok((content, digest))
    }

    /// Prepares evidence for the claimed source and decides which indexing
    /// operations its privacy stamp permits.
    async fn prepare_index_evidence(
        &self,
        tenant: &str,
        job: &IndexJob,
        resumed: Option<Vec<Unit>>,
    ) -> Result<PreparedEvidence> {
        let mime = job
            .file
            .data
            .get("mime")
            .and_then(Value::as_str)
            .context("Missing source MIME")?;
        let private = match job.file.data.get("privateContext") {
            Some(Value::Bool(private)) => *private,
            None => false,
            Some(_) => anyhow::bail!("Invalid source privacy flag"),
        };
        let needs_image =
            !self.lexical_only && !private && mime.starts_with("image/");

        // The adapter stamps private legacy files before the claim. Private
        // evidence is regenerated from the projection even on a retry.
        if !private && let Some(units) = resumed {
            let image = if needs_image {
                let (content, _) = self.source_content(job).await?;
                Some(base64::engine::general_purpose::STANDARD.encode(content))
            } else {
                None
            };
            return Ok(PreparedEvidence {
                units,
                warnings: Vec::new(),
                mode: if self.lexical_only {
                    EvidenceMode::Lexical
                } else {
                    EvidenceMode::Standard { image }
                },
            });
        }

        self.index
            .progress(tenant, job, IndexStage::Reading, 2)
            .await?;
        let (content, digest) = self.source_content(job).await?;
        let encoded =
            base64::engine::general_purpose::STANDARD.encode(content);
        let mode = if private || self.lexical_only {
            EvidenceMode::Lexical
        } else {
            EvidenceMode::Standard {
                image: needs_image.then(|| encoded.clone()),
            }
        };

        self.index
            .progress(tenant, job, IndexStage::Parsing, 10)
            .await?;
        let mut request = serde_json::Map::new();
        request.insert("mime".into(), json!(mime));
        request.insert("content".into(), Value::String(encoded));
        request
            .insert("checksum".into(), Value::String(format!("{digest:x}")));
        if private {
            request.insert("pseudonymized".into(), Value::Bool(true));
        }
        self.authorize_index(tenant, job).await?;
        let parsed: Parsed = serde_json::from_value(
            self.agent
                .tenant_document_operation(
                    tenant,
                    DocumentOperation::Parse,
                    Value::Object(request),
                )
                .await?,
        )?;
        ensure!(
            parsed.units.len() <= 2048 &&
                parsed.parser_revision.len() <= 128 &&
                parsed.warnings.len() <= MAX_INDEX_WARNINGS,
            "Invalid parsed evidence"
        );
        ensure!(
            !private ||
                (parsed.parser_revision == "private-v1" &&
                    parsed
                        .warnings
                        .iter()
                        .any(|warning| warning == "pseudonymized_text")),
            "Private indexing requires a projected document"
        );

        let units = parsed
            .units
            .into_iter()
            .map(|unit| Unit {
                id: unit_id(
                    &job.source_id,
                    &job.checksum,
                    unit.page.unwrap_or(0),
                    unit.start,
                    &unit.text,
                ),
                ordinal: unit.ordinal,
                text: unit.text,
                start: unit.start,
                end: unit.end,
                page: unit.page,
                facts: Vec::new(),
            })
            .collect();
        Ok(PreparedEvidence {
            units,
            warnings: parsed.warnings,
            mode,
        })
    }

    /// Extracts facts for one standard passage. Transport or decoding errors
    /// retain lexical availability and schedule another extraction attempt.
    async fn extract_passage(
        &self,
        tenant: &str,
        unit: &mut Unit,
        warnings: &mut Vec<String>,
    ) -> Result<bool> {
        let response = self
            .agent
            .tenant_document_operation(
                tenant,
                DocumentOperation::Extract,
                json!({"passages": [{"id": unit.id, "text": unit.text}]}),
            )
            .await
            .and_then(|value| Ok(serde_json::from_value::<Extracted>(value)?));
        match response {
            Ok(extracted) => extracted.apply_to(unit, warnings),
            Err(_) => {
                record_extraction_unavailable(warnings);
                Ok(false)
            },
        }
    }

    #[tracing::instrument(skip_all)]
    async fn index_job(
        &self,
        tenant: &str,
        job: &IndexJob,
        resumed: Option<Vec<Unit>>,
    ) -> Result<()> {
        self.authorize_index(tenant, job).await?;
        if self.lexical_only &&
            (!job.profiles.is_empty() || !job.completed.is_empty())
        {
            return Err(anyhow::Error::msg(ProfileChange));
        }
        let PreparedEvidence {
            units: mut indexed_units,
            mut warnings,
            mode,
        } = self.prepare_index_evidence(tenant, job, resumed).await?;
        let EvidenceMode::Standard { image } = mode else {
            for batch in indexed_units.chunks(32) {
                self.index.stage(tenant, job, batch, &[], None).await?;
            }
            self.index
                .progress(tenant, job, IndexStage::Publishing, 95)
                .await?;
            self.authorize_index(tenant, job).await?;
            return self.index.publish(tenant, job, None, &warnings).await;
        };

        let total_units = indexed_units.len().max(1);
        indexed_units.retain(|unit| !job.completed.contains(&unit.id));
        let resumed_units = total_units.saturating_sub(indexed_units.len());
        tracing::info!(
            event.name = "document.index.resumed",
            completed = resumed_units,
            pending = indexed_units.len()
        );
        // Publish bounded lexical evidence before cold model loading can delay
        // enrichment.
        for batch in indexed_units.chunks(32) {
            self.index.stage(tenant, job, batch, &[], None).await?;
        }
        if !indexed_units.is_empty() {
            let mut pending = warnings.clone();
            pending.truncate(MAX_INDEX_WARNINGS - 1);
            pending.push("enrichment_pending".into());
            self.authorize_index(tenant, job).await?;
            self.index.checkpoint(tenant, job, &pending).await?;
        }
        let profiles = self.document_profiles(tenant, image.is_some()).await?;
        if !job.profiles.is_empty() {
            let mut spaces: Vec<_> =
                profiles.iter().map(EmbeddingProfile::space_id).collect();
            spaces.sort_unstable();
            if spaces != job.profiles {
                return Err(anyhow::Error::msg(ProfileChange));
            }
        }
        let mut failed = HashSet::new();
        if profiles.is_empty() {
            warnings.push("embeddings_unavailable".into());
        }
        // Integer estimates bound progress writes independently of chunk
        // count.
        let mut reported = 10;
        for (batch, unit) in indexed_units.iter_mut().enumerate() {
            let ordinal = resumed_units + batch;
            let percent = u8::try_from(15 + 80 * ordinal / total_units)?;
            if percent > reported {
                self.index
                    .progress(tenant, job, IndexStage::Extracting, percent)
                    .await?;
                reported = percent;
            }
            self.authorize_index(tenant, job).await?;
            let extraction_complete =
                self.extract_passage(tenant, unit, &mut warnings).await?;
            let units = std::slice::from_ref(unit);
            let mut staged = false;
            if failed.len() < profiles.len() {
                let percent =
                    u8::try_from(15 + (80 * ordinal + 40) / total_units)?;
                if percent > reported {
                    self.index
                        .progress(tenant, job, IndexStage::Embedding, percent)
                        .await?;
                    reported = percent;
                }
                let facts: Vec<_> = unit
                    .facts
                    .iter()
                    .map(|fact| {
                        format!(
                            "{} {} {}",
                            fact.subject, fact.predicate, fact.object
                        )
                    })
                    .collect();
                for profile in &profiles {
                    if failed.contains(profile.space_id()) {
                        continue;
                    }
                    let texts = std::iter::once(unit.text.as_str())
                        .chain(facts.iter().map(String::as_str))
                        .collect();
                    self.authorize_index(tenant, job).await?;
                    let Ok(vectors) = self
                        .embeddings(
                            tenant,
                            profile,
                            texts,
                            false,
                            image_slots(facts.len(), image.as_deref()),
                        )
                        .await
                    else {
                        if failed.is_empty() {
                            warnings.push("embeddings_unavailable".into());
                        }
                        failed.insert(profile.space_id());
                        continue;
                    };
                    let features: Vec<_> = (-1..)
                        .zip(vectors)
                        .map(|(ordinal, embedding)| Feature {
                            unit_id: unit.id.clone(),
                            ordinal,
                            embedding,
                        })
                        .collect();
                    self.index
                        .stage(tenant, job, units, &features, Some(profile))
                        .await?;
                    staged = true;
                }
            }
            if !staged {
                self.index.stage(tenant, job, units, &[], None).await?;
            } else if extraction_complete && failed.is_empty() {
                self.index.complete(tenant, job, units, &profiles).await?;
            }
        }
        self.ensure_approved(tenant, &profiles).await?;
        let primary = profiles
            .iter()
            .map(EmbeddingProfile::space_id)
            .find(|id| !failed.contains(id));
        bound_index_warnings(&mut warnings);
        self.index
            .progress(tenant, job, IndexStage::Publishing, 95)
            .await?;
        self.authorize_index(tenant, job).await?;
        self.index.publish(tenant, job, primary, &warnings).await
    }

    /// Polls each tenant's eligible sources in bounded slots and renews the
    /// active leases. A failed operation is recorded against its own lease.
    /// Returns true if any slot succeeded so the host can immediately poll
    /// another fair round. Empty or entirely failed rounds require backoff.
    ///
    /// # Errors
    ///
    /// Returns an error if tenant discovery, claiming a source, or persisting
    /// its failure fails. Claimed work handles its own outcome before the
    /// sibling slots' errors are returned.
    pub async fn tick(&self) -> Result<bool> {
        use std::sync::atomic::{AtomicBool, Ordering};

        use crate::application::usecases::document_scheduling::{
            BATCH_SIZE, run,
        };

        let progressed = AtomicBool::new(false);
        let mut first_failure = None;
        for tenant in self.index.tenants_with_work().await? {
            let tenant = tenant.as_str();

            // Claim within each bounded slot so a failed claim cannot strand
            // a lease already acquired by another slot.
            let progressed = &progressed;
            let operations = (0..BATCH_SIZE).map(|_| async move {
                let Some(mut job) = self.index.claim(tenant).await? else {
                    return Ok(());
                };
                let resumed = job.units.take();
                let indexing = with_lease_renewal(
                    self.index_job(tenant, &job, resumed),
                    || self.index.renew(tenant, &job),
                );
                let result = tokio::time::timeout(
                    std::time::Duration::from_secs(900),
                    indexing,
                )
                .await;
                if matches!(result, Ok(Ok(()))) {
                    progressed.store(true, Ordering::Relaxed);
                } else {
                    tracing::warn!(
                        event.name = "document.index.interrupted",
                        timeout = result.is_err()
                    );
                    let code = match result {
                        Ok(Err(error)) if error.is::<ProfileChange>() => {
                            "profile_changed"
                        },
                        _ => "unavailable",
                    };
                    self.index.fail(tenant, &job, code).await?;
                }
                Ok(())
            });
            if let Err(error) = run(operations).await &&
                first_failure.is_none()
            {
                first_failure = Some(error);
            }
        }
        match first_failure {
            Some(error) => Err(error),
            None => Ok(progressed.into_inner()),
        }
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/document_workflows/fixtures.rs"]
mod workflow_tests;

#[cfg(test)]
#[path = "../../../../tests/support/document_workflows/authorization.rs"]
mod authorization_tests;
#[cfg(test)]
#[path = "../../../../tests/support/document_workflows/graph_view.rs"]
mod graph_view_tests;
#[cfg(test)]
#[path = "../../../../tests/support/document_workflows/lease_renewal.rs"]
mod lease_renewal_tests;
#[cfg(test)]
#[path = "../../../../tests/support/document_workflows/ranking.rs"]
mod ranking_tests;
