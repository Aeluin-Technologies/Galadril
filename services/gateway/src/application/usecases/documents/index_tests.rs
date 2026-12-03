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
use crate::domain::document_retrieval::SearchHit;
use crate::domain::pengolo::Record;

const TENANT: &str = "tenant-index";
const SOURCE: &[u8] = b"source passage";
const KEY: &str = "tenant-index/documents/source";
const PROFILE: &str =
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

#[derive(Debug, PartialEq)]
enum Call {
    Read,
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

type Claim = Result<Option<IndexJob>>;

#[derive(Default)]
struct Journal {
    calls: Mutex<Vec<Call>>,
    claims: Mutex<Option<VecDeque<Claim>>>,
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
impl DocumentIndex for Journal {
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
        _: IndexScope<'_>,
        _: &[GraphLink],
    ) -> Result<Vec<SearchHit>> {
        anyhow::bail!("Indexing must not read graph neighbors")
    }

    async fn graph_links(
        &self,
        _: IndexScope<'_>,
        _: &[String],
    ) -> Result<Vec<GraphLink>> {
        anyhow::bail!("Indexing must not read graph links")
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
        _: IndexScope<'_>,
        _: &[FactHit],
    ) -> Result<Vec<SearchHit>> {
        anyhow::bail!("Indexing must not expand search hits")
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
        _: IndexScope<'_>,
        _: Option<&[f32]>,
        _: Option<&str>,
    ) -> Result<Candidates> {
        anyhow::bail!("Indexing must not read search candidates")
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

struct Agent {
    journal: Arc<Journal>,
    parse_revision: &'static str,
    parse_warnings: Vec<String>,
    extraction_warning: Option<&'static str>,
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
                if self.extraction_warning == Some("extraction_unavailable") {
                    anyhow::bail!("Extraction temporarily unavailable");
                }
                let facts = if self.extraction_warning.is_none() {
                    json!([{"subject": "Alice", "predicate": "submitted", "object": "an appeal"}])
                } else {
                    json!([])
                };
                Ok(json!({
                    "passages": [{"id": id, "facts": facts}],
                    "warnings": self.extraction_warning.into_iter().collect::<Vec<_>>(),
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
            _ => anyhow::bail!(
                "Unexpected document operation: {}",
                operation.path()
            ),
        }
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
    extraction_warning: Option<&'static str>,
    embedding_profile: Option<&'static str>,
) -> (DocumentRetrieval, Arc<Journal>) {
    let journal = Arc::new(Journal::default());
    let agent = Arc::new(Agent {
        journal: Arc::clone(&journal),
        parse_revision,
        parse_warnings,
        extraction_warning,
        embedding_profile,
    });
    let index = journal.clone();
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
            Some("extraction_unavailable"),
            Some(PROFILE),
            vec!["extraction_unavailable"],
        ),
        (None, None, vec!["embeddings_unavailable"]),
        (
            Some("graph_extraction_unauthorized"),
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
