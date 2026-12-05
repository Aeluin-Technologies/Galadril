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
use crate::domain::document_retrieval::Fact;
use crate::domain::pengolo::Record;

const TENANT: &str = "tenant-index";
const SEARCH_TENANT: &str = "tenant-search";
const OWNER: &str = "reader";
const SEARCH_QUERY: &str = "appeal";
const SOURCE: &[u8] = b"source passage";
const KEY: &str = "tenant-index/documents/source";
const PROFILE: &str =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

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
        profile: Option<&str>,
    ) -> Result<()> {
        self.index_write(
            tenant,
            job,
            Call::Stage(
                unit_ids(units),
                features.iter().map(|feature| feature.ordinal).collect(),
                profile.map(str::to_owned),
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
        profile: Option<&str>,
    ) -> Result<Candidates> {
        let search = self
            .search
            .context("Indexing must not read search candidates")?;
        SearchScope::check(scope)?;
        ensure!(
            vector == Some([1.0].as_slice()) && profile == Some(PROFILE),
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
    async fn read(&self, key: &str) -> Result<FileChunks> {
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

    async fn download_url(&self, _: &str, _: u64) -> Result<String> {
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
                Ok(
                    json!({"profile_id": profile, "vectors": vec![vec![1.0]; count]}),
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

async fn search_fixture(scope: SearchScope) -> Result<SearchPage> {
    let journal = Arc::new(Journal {
        search: Some(scope),
        ..Journal::default()
    });
    let agent = Arc::new(Agent {
        journal: journal.clone(),
        parse_revision: "",
        parse_warnings: Vec::new(),
        extraction_issue: None,
        embedding_profile: Some(PROFILE),
    });
    let retrieval = DocumentRetrieval::new(
        Box::new(Arc::clone(&journal)),
        agent,
        journal.clone(),
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    let input = SearchInput::parse(json!({
        "query": SEARCH_QUERY,
        "mode": "hipporag2",
        "includeEskg": !matches!(scope, SearchScope::OversizedCandidates),
    }))?;

    let page = retrieval
        .search(SEARCH_TENANT, OWNER, &input, &QueryContext::default())
        .await?;

    let mut expected =
        vec![Call::Embed(vec![SEARCH_QUERY.into()], Vec::new())];
    if matches!(scope, SearchScope::OversizedCandidates) {
        expected.push(Call::RankSearch);
    } else {
        expected.extend([
            Call::ReadSearchLinks(vec!["seed".into()]),
            Call::ReadSearchLinks(vec!["expanded".into()]),
            Call::RankSearch,
            Call::ReadSearchLinks(vec!["seed".into(), "expanded".into()]),
        ]);
    }

    assert_eq!(journal.drain()?, expected);
    Ok(page)
}

#[tokio::test]
async fn document_search_publishes_only_revalidated_graph_ranking()
-> Result<()> {
    let page = search_fixture(SearchScope::Stable).await?;

    assert_eq!(page.engine, "hipporag2");
    assert!(page.warnings.is_empty());
    let mut hits = page.hits.iter();
    let expanded = hits.next().context("Search omitted graph evidence")?;
    assert_eq!(expanded.unit_id, "expanded");
    assert_eq!(expanded.graph_score, Some(0.9));
    assert_eq!(
        expanded
            .eskg_refs
            .first()
            .map(|link| link.event_id.as_str()),
        Some("event-b")
    );
    assert_eq!(hits.next().map(|hit| hit.unit_id.as_str()), Some("seed"));
    assert!(hits.next().is_none());
    Ok(())
}

#[tokio::test]
async fn document_search_discards_graph_ranking_after_policy_context_changes()
-> Result<()> {
    let page = search_fixture(SearchScope::Changed).await?;

    assert_eq!(page.engine, "first-stage");
    assert_eq!(page.warnings, ["eskg_scope_changed", "ranking_unavailable"]);
    let mut hits = page.hits.iter();
    let seed = hits
        .next()
        .context("Search lost its first-stage evidence")?;
    assert_eq!(seed.unit_id, "seed");
    assert!(seed.graph_score.is_none());
    assert!(seed.eskg_refs.is_empty());
    assert!(hits.next().is_none());
    Ok(())
}

#[tokio::test]
async fn document_search_retains_authorized_expansion_if_the_ranker_is_unavailable()
-> Result<()> {
    let page = search_fixture(SearchScope::RankUnavailable).await?;

    assert_eq!(page.engine, "first-stage");
    assert_eq!(page.warnings, ["ranking_unavailable"]);
    let mut hits = page.hits.iter();
    assert_eq!(hits.next().map(|hit| hit.unit_id.as_str()), Some("seed"));
    let expanded = hits
        .next()
        .context("Search lost authorized graph evidence")?;
    assert_eq!(expanded.unit_id, "expanded");
    assert!(expanded.graph_score.is_none());
    assert_eq!(
        expanded
            .eskg_refs
            .first()
            .map(|link| link.event_id.as_str()),
        Some("event-b")
    );
    assert!(hits.next().is_none());
    Ok(())
}

#[tokio::test]
async fn document_search_rejects_ranking_evidence_outside_the_sent_window()
-> Result<()> {
    let page = search_fixture(SearchScope::OversizedCandidates).await?;

    assert_eq!(page.engine, "first-stage");
    assert_eq!(page.warnings, ["ranking_unavailable"]);
    assert_eq!(page.hits.len(), 8);
    assert_eq!(
        page.hits.first().map(|hit| hit.unit_id.as_str()),
        Some("bounded-000")
    );
    Ok(())
}

fn job(private: bool, mime: &str) -> IndexJob {
    IndexJob {
        source_id: "fixture-document".into(),
        checksum: base64::engine::general_purpose::STANDARD
            .encode(Sha256::digest(SOURCE)),
        lease: "fixture-lease".into(),
        revision: "fixture-revision".into(),
        completed: HashSet::new(),
        profile: None,
        units: None,
        file: Record {
            id: "fixture-document".into(),
            owner_id: "fixture-owner".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 1,
            data: json!({"key": KEY, "mime": mime, "privateContext": private}),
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
    let objects = journal.clone();
    (
        DocumentRetrieval::new(
            index,
            agent,
            objects,
            TestAuthorization::new(AuthorizationDecision::Deny),
        ),
        journal,
    )
}

#[tokio::test]
async fn warning_budget_preserves_retry_and_denial_signals() -> Result<()> {
    for (extraction, embedding, expected) in [
        (
            Some(ExtractionIssue::Unavailable),
            Some(PROFILE),
            vec!["extraction_unavailable"],
        ),
        (None, None, vec!["embeddings_unavailable"]),
        (
            Some(ExtractionIssue::Warning("graph_extraction_unauthorized")),
            None,
            vec!["graph_extraction_unauthorized", "embeddings_unavailable"],
        ),
    ] {
        let (retrieval, journal) = fixture(
            "parser-v1",
            (0..8)
                .map(|index| format!("parser_warning_{index}"))
                .collect(),
            extraction,
            embedding,
        );
        retrieval
            .index_job(TENANT, &job(false, "text/plain"), None)
            .await?;
        let calls = journal.drain()?;
        let (Some(checkpoint), Some(extract)) = (
            calls.iter().position(|call| matches!(call, Call::Checkpoint(warnings) if warnings.iter().any(|warning| warning == "enrichment_pending"))),
            calls.iter().position(|call| matches!(call, Call::Extract(_))),
        ) else {
            anyhow::bail!("Indexing should checkpoint before requesting enrichment");
        };
        assert!(checkpoint < extract);
        assert!(!calls.iter().any(|call| matches!(call, Call::Complete(_))));
        let Some(Call::Publish(_, warnings)) = calls.last() else {
            anyhow::bail!("Indexing should publish its available evidence");
        };
        assert_eq!(warnings.len(), 8);
        for warning in expected {
            assert!(
                warnings.iter().any(|actual| actual == warning),
                "Publication discarded {warning}"
            );
        }
    }
    Ok(())
}

async fn run_extraction_issue(issue: ExtractionIssue) -> Result<Vec<Call>> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), Some(issue), Some(PROFILE));
    journal.schedule([Ok(Some(job(false, "text/plain"))), Ok(None)])?;

    retrieval.tick().await?;

    let calls = journal.drain()?;
    assert!(calls.iter().any(|call| matches!(
        call,
        Call::Checkpoint(warnings) if warnings == &["enrichment_pending"]
    )));
    Ok(calls)
}

#[tokio::test]
async fn indexing_extraction_response_missing_passage_retains_retry()
-> Result<()> {
    let calls = run_extraction_issue(ExtractionIssue::Missing).await?;

    assert!(!calls.iter().any(|call| matches!(call, Call::Complete(_))));
    assert_eq!(
        calls.last(),
        Some(&Call::Publish(
            Some(PROFILE.into()),
            vec!["extraction_unavailable".into()]
        ))
    );
    Ok(())
}

#[tokio::test]
async fn indexing_extraction_response_refusal_is_not_completed() -> Result<()>
{
    let calls = run_extraction_issue(ExtractionIssue::Warning(
        "graph_extraction_unauthorized",
    ))
    .await?;

    assert!(!calls.iter().any(|call| matches!(call, Call::Complete(_))));
    assert_eq!(
        calls.last(),
        Some(&Call::Publish(
            Some(PROFILE.into()),
            vec!["graph_extraction_unauthorized".into()]
        ))
    );
    Ok(())
}

#[tokio::test]
async fn indexing_extraction_response_with_no_accepted_facts_can_complete()
-> Result<()> {
    let calls = run_extraction_issue(ExtractionIssue::Warning(
        "graph_relations_rejected",
    ))
    .await?;

    assert!(calls.iter().any(|call| matches!(call, Call::Complete(_))));
    assert_eq!(
        calls.last(),
        Some(&Call::Publish(
            Some(PROFILE.into()),
            vec!["graph_relations_rejected".into()]
        ))
    );
    Ok(())
}

#[tokio::test]
async fn resumed_indexing_only_enriches_incomplete_passages() -> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let mut job = job(false, "text/plain");
    job.completed.insert("complete".into());
    job.profile = Some(PROFILE.into());
    retrieval
        .index_job(
            TENANT,
            &job,
            Some(vec![unit("complete", 0), unit("pending", 1)]),
        )
        .await?;

    assert_eq!(
        journal.drain()?,
        [
            Call::Stage(vec!["pending".into()], Vec::new(), None),
            Call::Checkpoint(vec!["enrichment_pending".into()]),
            Call::Progress(json!("extracting"), 55),
            Call::Extract("pending".into()),
            Call::Progress(json!("embedding"), 75),
            Call::Embed(
                vec!["pending".into(), "Alice submitted an appeal".into()],
                Vec::new(),
            ),
            Call::Stage(
                vec!["pending".into()],
                vec![-1, 0],
                Some(PROFILE.into())
            ),
            Call::Complete(vec!["pending".into()]),
            Call::Progress(json!("publishing"), 95),
            Call::Publish(Some(PROFILE.into()), Vec::new()),
        ]
    );
    Ok(())
}

#[tokio::test]
async fn private_indexing_reparses_and_publishes_only_projected_lexical_evidence()
-> Result<()> {
    let (retrieval, journal) =
        fixture("private-v1", vec!["pseudonymized_text".into()], None, None);
    let job = job(true, "text/plain");
    retrieval
        .index_job(TENANT, &job, Some(vec![unit("stale", 0)]))
        .await?;
    let projected =
        unit_id(&job.source_id, &job.checksum, 0, 0, "parsed passage");
    assert_eq!(
        journal.drain()?,
        [
            Call::Progress(json!("reading"), 2),
            Call::Read,
            Call::Progress(json!("parsing"), 10),
            Call::Parse { private: true },
            Call::Stage(vec![projected], Vec::new(), None),
            Call::Progress(json!("publishing"), 95),
            Call::Publish(None, vec!["pseudonymized_text".into()]),
        ]
    );
    Ok(())
}

#[tokio::test]
async fn private_indexing_rejects_an_unprojected_parse() -> Result<()> {
    let (retrieval, journal) = fixture("parser-v1", Vec::new(), None, None);

    let result = retrieval
        .index_job(TENANT, &job(true, "text/plain"), None)
        .await;

    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Private indexing requires a projected document")
    );
    assert_eq!(
        journal.drain()?,
        [
            Call::Progress(json!("reading"), 2),
            Call::Read,
            Call::Progress(json!("parsing"), 10),
            Call::Parse { private: true },
        ]
    );
    Ok(())
}

#[tokio::test]
async fn resumed_image_enrichment_reads_the_pinned_source_without_reparsing()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));

    retrieval
        .index_job(
            TENANT,
            &job(false, "image/png"),
            Some(vec![unit("image-passage", 0)]),
        )
        .await?;

    let calls = journal.drain()?;
    assert_eq!(calls.first(), Some(&Call::Read));
    assert!(!calls.iter().any(|call| matches!(call, Call::Parse { .. })));
    assert!(calls.contains(&Call::Embed(
        vec!["image-passage".into(), "Alice submitted an appeal".into()],
        vec![Some("c291cmNlIHBhc3NhZ2U=".into()), None],
    )));
    assert_eq!(
        calls.last(),
        Some(&Call::Publish(Some(PROFILE.into()), Vec::new()))
    );
    Ok(())
}

#[tokio::test]
async fn profile_change_cannot_publish_or_complete_resumed_enrichment()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let mut job = job(false, "text/plain");
    job.profile = Some("b".repeat(64));

    let result = retrieval
        .index_job(TENANT, &job, Some(vec![unit("pending", 0)]))
        .await;

    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Embedding profile changed during indexing")
    );
    let calls = journal.drain()?;
    assert!(
        calls.contains(&Call::Checkpoint(vec!["enrichment_pending".into()]))
    );
    assert!(
        !calls
            .iter()
            .any(|call| matches!(call, Call::Complete(_) | Call::Publish(..)))
    );
    Ok(())
}

#[tokio::test]
async fn stale_source_content_never_reaches_parser_or_checkpoint() -> Result<()>
{
    let (retrieval, journal) = fixture("parser-v1", Vec::new(), None, None);
    let mut job = job(false, "text/plain");
    job.checksum = base64::engine::general_purpose::STANDARD
        .encode(Sha256::digest(b"previous source"));
    let result = retrieval.index_job(TENANT, &job, None).await;
    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Source checksum mismatch")
    );
    assert_eq!(
        journal.drain()?,
        [Call::Progress(json!("reading"), 2), Call::Read]
    );
    Ok(())
}

#[tokio::test]
async fn malformed_privacy_flags_stop_indexing_before_source_access()
-> Result<()> {
    for value in [Value::Null, json!("true"), json!(1)] {
        let (retrieval, journal) =
            fixture("parser-v1", Vec::new(), None, None);
        let mut job = job(false, "text/plain");
        job.file
            .data
            .as_object_mut()
            .context("File fixture needs metadata")?
            .insert("privateContext".to_owned(), value);

        let result = retrieval.index_job(TENANT, &job, None).await;
        assert_eq!(
            result.err().map(|error| error.to_string()).as_deref(),
            Some("Invalid source privacy flag")
        );
        assert!(journal.drain()?.is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn missing_privacy_flag_preserves_indexing_for_legacy_public_sources()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let mut job = job(false, "text/plain");
    job.file
        .data
        .as_object_mut()
        .context("File fixture needs metadata")?
        .remove("privateContext");

    retrieval.index_job(TENANT, &job, None).await?;
    let calls = journal.drain()?;
    assert!(calls.contains(&Call::Parse { private: false }));
    assert_eq!(
        calls.last(),
        Some(&Call::Publish(Some(PROFILE.to_owned()), Vec::new()))
    );
    Ok(())
}

#[tokio::test]
async fn invalid_checksum_length_never_reads_objects() -> Result<()> {
    let (retrieval, journal) = fixture("parser-v1", Vec::new(), None, None);
    let mut job = job(false, "text/plain");
    job.checksum = base64::engine::general_purpose::STANDARD.encode(b"short");

    let result = retrieval.index_job(TENANT, &job, None).await;
    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Invalid source checksum length")
    );
    assert_eq!(journal.drain()?, [Call::Progress(json!("reading"), 2)]);
    Ok(())
}

#[tokio::test]
async fn failed_claim_does_not_strand_the_other_indexing_slot() -> Result<()> {
    let (retrieval, journal) = fixture("parser-v1", Vec::new(), None, None);
    let mut stale = job(false, "text/plain");
    stale.checksum = base64::engine::general_purpose::STANDARD
        .encode(Sha256::digest(b"previous source"));
    journal.schedule([
        Err(anyhow::anyhow!("Claim unavailable")),
        Ok(Some(stale)),
    ])?;

    let result = retrieval.tick().await;
    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Claim unavailable")
    );
    assert_eq!(
        journal.drain()?,
        [
            Call::Progress(json!("reading"), 2),
            Call::Read,
            Call::Failed("unavailable".into())
        ]
    );
    Ok(())
}

#[tokio::test]
async fn empty_claim_slot_does_not_prevent_a_resumed_job_from_publishing()
-> Result<()> {
    let (retrieval, journal) = fixture("parser-v1", Vec::new(), None, None);
    let mut resumed = job(false, "text/plain");
    resumed.units = Some(vec![unit("completed", 0)]);
    resumed.completed.insert("completed".into());
    resumed.profile = Some(PROFILE.into());
    journal.schedule([Ok(None), Ok(Some(resumed))])?;

    retrieval.tick().await?;
    assert_eq!(
        journal.drain()?,
        [
            Call::Progress(json!("publishing"), 95),
            Call::Publish(Some(PROFILE.into()), Vec::new())
        ]
    );
    Ok(())
}
