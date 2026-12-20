use std::collections::{BTreeMap, VecDeque};
use std::sync::Mutex;

use axum::body::Bytes;

use super::*;
use crate::application::ports::conversation_agent::{
    AgentModelCatalog, AgentRequest, AgentStream,
};
use crate::application::ports::document_index::{Candidates, FactHit};
use crate::application::ports::pengolo_store::{FileChunks, StagedFile};
use crate::application::test_support::{
    AuthorizationDecision, TestAuthorization,
};
use crate::application::usecases::embedding::tests::fixture_profile;
use crate::domain::document_retrieval::Fact;
use crate::domain::pengolo::Record;

const TENANT: &str = "tenant-index";
const SEARCH_TENANT: &str = "tenant-search";
const OWNER: &str = "reader";
const SEARCH_QUERY: &str = "appeal";
const SOURCE: &[u8] = b"source passage";
const KEY: &str = "tenant-index/documents/source";
const PROFILE: &str =
    "6f8ca4caf0eca95d87a7024a6057c53c0e21d31d39e302579a2bc3443fb75ec3";

#[derive(Debug, PartialEq)]
enum Call {
    Read,
    ReadSearchLinks(Vec<String>),
    RankSearch,
    Progress(Value, u8),
    Parse { private: bool },
    Extract(String),
    Embed(Vec<String>, Vec<Option<String>>),
    Stage(Vec<String>, Vec<i32>, Option<String>),
    Checkpoint(Vec<String>),
    Complete(Vec<String>),
    Publish(Option<String>, Vec<String>),
    Failed(String),
}

#[derive(Clone, Copy)]
enum SearchScope {
    Stable,
    Changed,
    OversizedCandidates,
    RankUnavailable,
}

impl SearchScope {
    fn check(index_scope: IndexScope<'_>) -> Result<()> {
        let parameters = index_scope.input.parameters();
        ensure!(
            index_scope.tenant == SEARCH_TENANT &&
                index_scope.owner == OWNER &&
                parameters.query == SEARCH_QUERY &&
                parameters.mode == SearchMode::Hipporag2,
            "Search escaped its caller and mode"
        );
        Ok(())
    }
}

type Claim = Result<Option<IndexJob>>;

#[derive(Default)]
struct Journal {
    calls: Mutex<Vec<Call>>,
    claims: Mutex<Option<VecDeque<Claim>>>,
    search: Option<SearchScope>,
}

impl Journal {
    fn schedule(&self, claims: [Claim; 2]) -> Result<()> {
        let mut scheduled = self.claims.lock().map_err(|error| {
            anyhow::anyhow!("Index scheduler fixture poisoned: {error}")
        })?;
        *scheduled = Some(claims.into());
        Ok(())
    }

    fn record(&self, call: Call) -> Result<()> {
        self.calls
            .lock()
            .map_err(|error| {
                anyhow::anyhow!("Index journal poisoned: {error}")
            })?
            .push(call);
        Ok(())
    }

    fn drain(&self) -> Result<Vec<Call>> {
        self.calls
            .lock()
            .map(|mut calls| std::mem::take(&mut *calls))
            .map_err(|error| {
                anyhow::anyhow!("Index journal poisoned: {error}")
            })
    }

    fn index_write(
        &self,
        tenant: &str,
        job: &IndexJob,
        call: Call,
    ) -> Result<()> {
        ensure!(
            tenant == TENANT &&
                job.source_id == "fixture-document" &&
                job.revision == "fixture-revision" &&
                job.lease == "fixture-lease",
            "Index write escaped its current work lease"
        );
        self.record(call)
    }
}

#[async_trait::async_trait]
impl EmbeddingProfiles for Journal {
    async fn profiles(
        &self,
        tenant: &str,
        role: crate::application::ports::embedding_profiles::EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        anyhow::ensure!(matches!(role,crate::application::ports::embedding_profiles::EmbeddingUse::Document));
        ensure!(matches!(tenant, TENANT | SEARCH_TENANT), "Invalid tenant");
        Ok(vec![fixture_profile(1, "r1")?])
    }
}

fn unit_ids(units: &[Unit]) -> Vec<String> {
    units.iter().map(|unit| unit.id.clone()).collect()
}

#[async_trait::async_trait]
impl DocumentIndex for Arc<Journal> {
    async fn progress(
        &self,
        tenant: &str,
        job: &IndexJob,
        stage: IndexStage,
        percent: u8,
    ) -> Result<()> {
        self.index_write(
            tenant,
            job,
            Call::Progress(serde_json::to_value(stage)?, percent),
        )
    }

    async fn stage(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        features: &[Feature],
        profile: Option<&EmbeddingProfile>,
    ) -> Result<()> {
        self.index_write(
            tenant,
            job,
            Call::Stage(
                unit_ids(units),
                features.iter().map(|feature| feature.ordinal).collect(),
                profile.map(|p| p.space_id().to_owned()),
            ),
        )
    }

    async fn checkpoint(
        &self,
        tenant: &str,
        job: &IndexJob,
        warnings: &[String],
    ) -> Result<()> {
        self.index_write(tenant, job, Call::Checkpoint(warnings.to_vec()))
    }

    async fn complete(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        _profiles: &[EmbeddingProfile],
    ) -> Result<()> {
        self.index_write(tenant, job, Call::Complete(unit_ids(units)))
    }

    async fn publish(
        &self,
        tenant: &str,
        job: &IndexJob,
        profile: Option<&str>,
        warnings: &[String],
    ) -> Result<()> {
        self.index_write(
            tenant,
            job,
            Call::Publish(profile.map(str::to_owned), warnings.to_vec()),
        )
    }

    async fn graph_expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[GraphLink],
    ) -> Result<Vec<SearchHit>> {
        ensure!(
            self.search.is_some(),
            "Indexing must not read graph neighbors"
        );
        SearchScope::check(scope)?;
        ensure!(
            seeds
                .iter()
                .map(|seed| seed.passage_id.as_str())
                .eq(["seed"]),
            "Graph expansion must use the authorized seed"
        );
        Ok(vec![graph_hit("expanded")])
    }

    async fn graph_links(
        &self,
        scope: IndexScope<'_>,
        units: &[String],
    ) -> Result<Vec<GraphLink>> {
        let search =
            self.search.context("Indexing must not read graph links")?;
        SearchScope::check(scope)?;
        self.record(Call::ReadSearchLinks(units.to_vec()))?;
        let seed = graph_link("seed", "entity-a", "event-a");
        let mut expanded = graph_link("expanded", "entity-a", "event-b");
        match units
            .iter()
            .map(String::as_str)
            .collect::<Vec<_>>()
            .as_slice()
        {
            ["seed"] => Ok(vec![seed]),
            ["expanded"] => Ok(vec![expanded]),
            ["seed", "expanded"] => {
                if matches!(search, SearchScope::Changed) {
                    expanded.state_type = Some("different".into());
                }
                Ok(vec![seed, expanded])
            },
            _ => anyhow::bail!("Unexpected graph evidence scope"),
        }
    }

    async fn enqueue(&self, _: &str, _: &str) -> Result<()> {
        anyhow::bail!("This fixture already owns a claimed job")
    }

    async fn tenants_with_work(&self) -> Result<Vec<String>> {
        let claims = self.claims.lock().map_err(|error| {
            anyhow::anyhow!("Index scheduler fixture poisoned: {error}")
        })?;
        ensure!(claims.is_some(), "This fixture already owns a claimed job");
        Ok(vec![TENANT.to_owned()])
    }

    async fn claim(&self, tenant: &str) -> Result<Option<IndexJob>> {
        ensure!(tenant == TENANT, "Claim escaped the active tenant");
        self.claims
            .lock()
            .map_err(|error| {
                anyhow::anyhow!("Index scheduler fixture poisoned: {error}")
            })?
            .as_mut()
            .and_then(VecDeque::pop_front)
            .context("No scheduled claim for this indexing slot")?
    }

    async fn renew(&self, tenant: &str, job: &IndexJob) -> Result<()> {
        ensure!(
            tenant == TENANT && job.lease == "fixture-lease",
            "Renewal escaped its work lease"
        );
        Ok(())
    }

    async fn expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[FactHit],
    ) -> Result<Vec<SearchHit>> {
        ensure!(
            self.search.is_some(),
            "Indexing must not expand search hits"
        );
        SearchScope::check(scope)?;
        ensure!(
            seeds
                .iter()
                .map(|seed| seed.passage_id.as_str())
                .eq(["seed"]),
            "Repeated recognizer indices must resolve to one fact"
        );
        Ok(vec![graph_hit("seed")])
    }

    async fn fail(
        &self,
        tenant: &str,
        job: &IndexJob,
        code: &str,
    ) -> Result<()> {
        self.index_write(tenant, job, Call::Failed(code.to_owned()))
    }

    async fn candidates(
        &self,
        scope: IndexScope<'_>,
        vector: Option<&[f32]>,
        profile: Option<&EmbeddingProfile>,
    ) -> Result<Candidates> {
        let search = self
            .search
            .context("Indexing must not read search candidates")?;
        SearchScope::check(scope)?;
        ensure!(
            vector == Some([1.0].as_slice()) &&
                profile.map(EmbeddingProfile::space_id) == Some(PROFILE),
            "Search must use the verified query embedding"
        );
        if matches!(search, SearchScope::OversizedCandidates) {
            return Ok(Candidates {
                hits: (0..=256)
                    .map(|number| graph_hit(&format!("bounded-{number:03}")))
                    .collect(),
                lexical: Vec::new(),
                dense: Vec::new(),
                facts: Vec::new(),
                lexical_backend: "fixture".into(),
            });
        }
        Ok(Candidates {
            hits: vec![graph_hit("seed")],
            lexical: vec!["seed".into()],
            dense: Vec::new(),
            facts: vec![FactHit {
                passage_id: "seed".into(),
                ordinal: 0,
                fact: Fact {
                    subject: "Alice".into(),
                    predicate: "submits".into(),
                    object: "appeal".into(),
                },
                similarity: 0.9,
            }],
            lexical_backend: "fixture".into(),
        })
    }
}

#[async_trait::async_trait]
impl PengoloObjects for Journal {
    async fn read(&self, key: &str, _: &str) -> Result<FileChunks> {
        ensure!(key == KEY, "Indexing must read only the claimed source");
        self.record(Call::Read)?;
        let (first, last) = SOURCE.split_at(6);
        Ok(Box::pin(futures::stream::iter([
            Ok(Bytes::from_static(first)),
            Ok(Bytes::from_static(last)),
        ])))
    }

    async fn write_staging(&self, _: &StagedFile<'_>, _: Bytes) -> Result<()> {
        anyhow::bail!("Indexing must not write staged objects")
    }

    async fn upload_url(
        &self,
        _: &StagedFile<'_>,
    ) -> Result<(String, BTreeMap<String, String>)> {
        anyhow::bail!("Indexing must not issue an upload URL")
    }

    async fn finalize(&self, _: &StagedFile<'_>) -> Result<i64> {
        anyhow::bail!("Indexing must not finalize uploads")
    }

    async fn delete_staging(&self, _: &str) -> Result<()> {
        anyhow::bail!("Indexing must not remove staged objects")
    }

    async fn download_url(&self, _: &str, _: &str, _: u64) -> Result<String> {
        anyhow::bail!("Indexing must not issue a download URL")
    }

    async fn delete(&self, _: &str) -> Result<()> {
        anyhow::bail!("Indexing must not remove the source")
    }
}

#[derive(Clone, Copy)]
enum ExtractionIssue {
    Missing,
    Unavailable,
    Warning(&'static str),
}

struct Agent {
    journal: Arc<Journal>,
    parse_revision: &'static str,
    parse_warnings: Vec<String>,
    extraction_issue: Option<ExtractionIssue>,
    embedding_profile: Option<&'static str>,
}

#[async_trait::async_trait]
impl ConversationAgent for Agent {
    async fn models(&self) -> Result<AgentModelCatalog> {
        anyhow::bail!("Indexing must not query model catalogs")
    }

    async fn start(&self, _: AgentRequest<'_>) -> Result<AgentStream> {
        anyhow::bail!("Indexing must not start a conversation")
    }

    async fn document_operation(
        &self,
        operation: DocumentOperation,
        request: Value,
    ) -> Result<Value> {
        match operation {
            DocumentOperation::Parse => {
                ensure!(
                    request.get("content").and_then(Value::as_str) ==
                        Some("c291cmNlIHBhc3NhZ2U="),
                    "Parser input must match the claimed source"
                );
                self.journal.record(Call::Parse {
                    private: request
                        .get("pseudonymized")
                        .and_then(Value::as_bool) ==
                        Some(true),
                })?;
                Ok(json!({
                    "parser_revision": self.parse_revision,
                    "units": [{"ordinal": 0, "text": "parsed passage", "start": 0, "end": 14, "page": null}],
                    "warnings": self.parse_warnings,
                }))
            },
            DocumentOperation::Extract => {
                let id = request
                    .pointer("/passages/0/id")
                    .and_then(Value::as_str)
                    .context("Indexing must identify evidence to extract")?;
                self.journal.record(Call::Extract(id.to_owned()))?;
                let (facts, warnings) = match self.extraction_issue {
                    Some(ExtractionIssue::Missing) => {
                        return Ok(json!({"passages": [], "warnings": []}));
                    },
                    Some(ExtractionIssue::Unavailable) => {
                        anyhow::bail!("Extraction temporarily unavailable");
                    },
                    Some(ExtractionIssue::Warning(warning)) => {
                        (json!([]), vec![warning])
                    },
                    None => (
                        json!([{"subject": "Alice", "predicate": "submitted", "object": "an appeal"}]),
                        Vec::new(),
                    ),
                };
                Ok(json!({
                    "passages": [{"id": id, "facts": facts}],
                    "warnings": warnings,
                }))
            },
            DocumentOperation::Embed => {
                let texts: Vec<String> = serde_json::from_value(
                    request
                        .get("texts")
                        .cloned()
                        .context("Embedding needs passages")?,
                )?;
                let images: Vec<Option<String>> = serde_json::from_value(
                    request
                        .get("images")
                        .cloned()
                        .context("Embedding needs image slots")?,
                )?;
                let count = texts.len();
                self.journal.record(Call::Embed(texts, images))?;
                let profile = self
                    .embedding_profile
                    .context("Embedding temporarily unavailable")?;
                let configured = fixture_profile(1, "r1")?;
                ensure!(
                    profile == configured.space_id(),
                    "Unexpected fixture space"
                );
                let encoder = if request
                    .get("query")
                    .and_then(Value::as_bool)
                    .context("Missing direction")?
                {
                    configured.query()
                } else {
                    configured.index()
                };
                ensure!(
                    request.get("execution_id").and_then(Value::as_str) ==
                        Some(encoder.execution_id()) &&
                        request.get("purpose").and_then(Value::as_str) ==
                            Some("document"),
                    "Wrong execution request"
                );
                Ok(
                    json!({"profile_id":encoder.execution_id(),"encoder":encoder,"vectors": vec![vec![1.0];count]}),
                )
            },
            DocumentOperation::Recognize if self.journal.search.is_some() => {
                ensure!(
                    request.get("query").and_then(Value::as_str) ==
                        Some(SEARCH_QUERY),
                    "Recognition must use the scoped query"
                );
                Ok(json!({"indices": [0, 0], "warnings": []}))
            },
            DocumentOperation::Rank
                if matches!(
                    self.journal.search,
                    Some(SearchScope::OversizedCandidates)
                ) =>
            {
                let sent = request
                    .get("passages")
                    .and_then(Value::as_array)
                    .context(
                    "Rank request must carry its candidate window",
                )?;
                ensure!(
                    sent.len() == 256 &&
                        sent.last().and_then(|item| item.get("id")) ==
                            Some(&json!("bounded-255")),
                    "Rank request sent an unexpected candidate window"
                );
                self.journal.record(Call::RankSearch)?;
                Ok(json!({
                    "passages": [{"id": "bounded-256", "score": 0.8}],
                    "warnings": [],
                    "reranker_profile": "fixture",
                    "engine": "hipporag2",
                }))
            },
            DocumentOperation::Rank if self.journal.search.is_some() => {
                ensure!(
                    request.get("embedding_profile") ==
                        Some(&serde_json::to_value(fixture_profile(
                            1, "r1"
                        )?)?) &&
                        request.pointer("/recognized/indices") ==
                            Some(&json!([0])) &&
                        request.pointer("/passages/0/id") ==
                            Some(&json!("seed")) &&
                        request.pointer("/passages/1/id") ==
                            Some(&json!("expanded")) &&
                        request.pointer("/eskg_links/1/event_id") ==
                            Some(&json!("event-b")) &&
                        request
                            .pointer("/eskg_links/1/state_type")
                            .is_none(),
                    "Rank input must preserve ordering, graph links and privacy"
                );
                self.journal.record(Call::RankSearch)?;
                if matches!(
                    self.journal.search,
                    Some(SearchScope::RankUnavailable)
                ) {
                    anyhow::bail!("Fixture ranker unavailable");
                }
                Ok(json!({
                    "passages": [
                        {"id": "expanded", "score": 0.8, "graph_score": 0.9},
                        {"id": "seed", "score": 0.5},
                    ],
                    "warnings": [],
                    "reranker_profile": "fixture",
                    "engine": "hipporag2",
                }))
            },
            _ => anyhow::bail!(
                "Unexpected document operation: {}",
                operation.path()
            ),
        }
    }
}

pub(super) fn graph_hit(id: &str) -> SearchHit {
    SearchHit {
        file: crate::domain::pengolo::Record {
            id: id.into(),
            owner_id: "reader".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 1,
            data: Value::Null,
        },
        source_id: id.into(),
        source_checksum: "checksum".into(),
        unit_id: id.into(),
        filename: "fixture.txt".into(),
        mime: "text/plain".into(),
        text: id.into(),
        page: None,
        start: 0,
        end: 1,
        similarity: None,
        relevance: None,
        rank_score: 0.0,
        graph_score: None,
        facts: Vec::new(),
        eskg_refs: Vec::new(),
    }
}

pub(super) fn graph_link(
    passage: &str,
    entity: &str,
    event: &str,
) -> GraphLink {
    GraphLink {
        passage_id: passage.into(),
        entity_id: entity.into(),
        event_id: event.into(),
        state_type: Some("legal".into()),
    }
}

fn job(private: bool, mime: &str) -> IndexJob {
    IndexJob {
        source_id: "fixture-document".into(),
        checksum: base64::engine::general_purpose::STANDARD
            .encode(Sha256::digest(SOURCE)),
        lease: "fixture-lease".into(),
        revision: "fixture-revision".into(),
        completed: HashSet::new(),
        profiles: Vec::new(),
        units: None,
        file: Record {
            id: "fixture-document".into(),
            owner_id: "fixture-owner".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 1,
            data: json!({"key": KEY, "mime": mime, "privateContext": private,"uploadPolicy":"contract","originalName":"document.txt","size":SOURCE.len()}),
        },
    }
}

fn unit(id: &str, ordinal: i32) -> Unit {
    Unit {
        id: id.into(),
        ordinal,
        text: id.into(),
        start: 0,
        end: 14,
        page: None,
        facts: Vec::new(),
    }
}

fn fixture(
    parse_revision: &'static str,
    parse_warnings: Vec<String>,
    extraction_issue: Option<ExtractionIssue>,
    embedding_profile: Option<&'static str>,
) -> (DocumentRetrieval, Arc<Journal>) {
    let journal = Arc::new(Journal::default());
    let agent = Arc::new(Agent {
        journal: Arc::clone(&journal),
        parse_revision,
        parse_warnings,
        extraction_issue,
        embedding_profile,
    });
    let index = Box::new(Arc::clone(&journal));
    let objects = std::sync::Arc::clone(&journal);
    (
        DocumentRetrieval::new(
            index,
            agent,
            objects,
            TestAuthorization::new(AuthorizationDecision::Allow),
            std::sync::Arc::clone(&journal) as _,
            Arc::new(
                crate::application::ports::upload_journal::fixture::Policy,
            ),
        ),
        journal,
    )
}

#[path = "indexing.rs"]
mod indexing;
#[path = "scheduling.rs"]
mod scheduling;
#[path = "search.rs"]
mod search;
#[path = "source.rs"]
mod source;
