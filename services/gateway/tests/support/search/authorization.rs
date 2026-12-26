use super::*;

#[tokio::test]
async fn chronology_never_returns_denied_or_cross_scope_evidence() -> Result<()>
{
    let filter = crate::domain::evidence::EvidenceFilter {
        from_ms: 0,
        until_ms: 1000,
        originator: None,
        participant: None,
        correlation_id: None,
        document_id: None,
        ontology_id: None,
    };
    let context = QueryContext::default();
    let allowed = service(AuthorizationDecision::Allow);
    let page = allowed
        .evidence(
            "tenant_a",
            "user_a",
            &context,
            crate::application::usecases::evidence::EvidenceRequest {
                filter: filter.clone(),
                query: None,
                limit: 1,
                after: None,
            },
        )
        .await?;
    ensure!(page.items.len() == 1);
    ensure!(
        page.items
            .first()
            .is_some_and(|row| row.event_id == "event-1")
    );
    let denied = service(AuthorizationDecision::Deny)
        .evidence(
            "tenant_a",
            "user_a",
            &context,
            crate::application::usecases::evidence::EvidenceRequest {
                filter: filter.clone(),
                query: None,
                limit: 10,
                after: None,
            },
        )
        .await?;
    ensure!(denied.items.is_empty());
    ensure!(
        service(AuthorizationDecision::Fail)
            .evidence(
                "tenant_a",
                "user_a",
                &context,
                crate::application::usecases::evidence::EvidenceRequest {
                    filter: filter.clone(),
                    query: None,
                    limit: 10,
                    after: None
                }
            )
            .await
            .is_err()
    );
    if let Some(cursor) = page.after {
        ensure!(
            allowed
                .evidence(
                    "tenant_a",
                    "other",
                    &context,
                    crate::application::usecases::evidence::EvidenceRequest {
                        filter,
                        query: None,
                        limit: 1,
                        after: Some(&cursor)
                    }
                )
                .await
                .is_err()
        );
    }
    Ok(())
}

struct SelectiveRanker {
    ranked: Arc<std::sync::atomic::AtomicBool>,
    retain_first: bool,
}

#[async_trait::async_trait]
impl ConversationAgent for SelectiveRanker {
    async fn models(&self) -> Result<AgentModelCatalog> {
        bail!("Unexpected catalog request")
    }

    async fn start(&self, _: AgentRequest<'_>) -> Result<AgentStream> {
        bail!("Unexpected generation")
    }

    async fn document_operation(
        &self,
        operation: DocumentOperation,
        request: Value,
    ) -> Result<Value> {
        ensure!(matches!(operation, DocumentOperation::Rank));
        self.ranked
            .store(true, std::sync::atomic::Ordering::Release);
        ensure!(
            request.pointer("/passages/0/id") ==
                Some(&Value::String("a".repeat(64)))
        );
        ensure!(
            request.pointer("/passages/1/id") ==
                Some(&Value::String("b".repeat(64)))
        );
        let passages: Vec<_> = self
            .retain_first
            .then(|| serde_json::json!({"id":"a".repeat(64),"score":0.75}))
            .into_iter()
            .collect();
        Ok(serde_json::json!({"engine":"test","passages":passages}))
    }
}

#[tokio::test]
async fn evidence_rechecks_discarded_inputs_and_selectors_before_release()
-> Result<()> {
    for resource in [
        "unrelated",
        "event-2",
        "event-1",
        "file-1",
        "ontology-1",
        "tenant_a",
    ] {
        for retain_first in [true, false] {
            let ranked = Arc::new(std::sync::atomic::AtomicBool::new(false));
            let ranker: Arc<dyn ConversationAgent> =
                Arc::new(SelectiveRanker {
                    ranked: Arc::clone(&ranked),
                    retain_first,
                });
            let search = SearchService::new(
                Arc::new(MemoryStates),
                Arc::new(MemorySearch),
                Arc::new(MemoryEmbedding),
                Arc::new(SearchGrants::RevokeOnRank {
                    final_event_check: false.into(),
                    resource,
                    ranked: Arc::clone(&ranked),
                }),
            );
            search.set_evidence_runtime(Arc::downgrade(&ranker))?;
            let result = search
                .evidence(
                    "tenant_a",
                    "user_a",
                    &QueryContext::default(),
                    crate::application::usecases::evidence::EvidenceRequest {
                        filter: crate::domain::evidence::EvidenceFilter {
                            from_ms: 0,
                            until_ms: 1000,
                            originator: None,
                            participant: None,
                            correlation_id: None,
                            document_id: Some("file-1".into()),
                            ontology_id: Some("ontology-1".into()),
                        },
                        query: Some("joint"),
                        limit: 2,
                        after: None,
                    },
                )
                .await;
            ensure!(ranked.load(std::sync::atomic::Ordering::Acquire));
            if resource == "unrelated" {
                ensure!(result?.items.len() == usize::from(retain_first));
            } else {
                ensure!(
                    result.is_err(),
                    "Released ranking after revoking {resource}"
                );
            }
        }
    }
    Ok(())
}

#[tokio::test]
async fn evidence_scan_revocation_stops_chronology_and_transfer() -> Result<()>
{
    for query in [None, Some("alpha")] {
        let ranked = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let agent: Arc<dyn ConversationAgent> = Arc::new(SelectiveRanker {
            ranked: Arc::clone(&ranked),
            retain_first: true,
        });
        let search = SearchService::new(
            Arc::new(MemoryStates),
            Arc::new(MemorySearch),
            Arc::new(MemoryEmbedding),
            Arc::new(SearchGrants::OncePerEvent(false.into())),
        );
        search.set_evidence_runtime(Arc::downgrade(&agent))?;
        let result = search
            .evidence(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                crate::application::usecases::evidence::EvidenceRequest {
                    filter: crate::domain::evidence::EvidenceFilter {
                        from_ms: 0,
                        until_ms: 1000,
                        originator: None,
                        participant: None,
                        correlation_id: None,
                        document_id: None,
                        ontology_id: None,
                    },
                    query,
                    limit: 1,
                    after: None,
                },
            )
            .await;
        ensure!(!ranked.load(std::sync::atomic::Ordering::Acquire));
        ensure!(
            result.is_err_and(
                |e| e.to_string() == "Evidence authorization changed"
            )
        );
    }
    Ok(())
}

#[tokio::test]
async fn navigation_rechecks_administrator_authority_and_never_caches_an_allow()
-> Result<()> {
    let context = QueryContext::default();
    let allowed = service(AuthorizationDecision::Allow);
    ensure!(
        !allowed
            .navigation("tenant_a", "user_a", &context, "role")
            .await?
            .is_empty()
    );
    let denied = service(AuthorizationDecision::Deny);
    ensure!(
        denied
            .navigation("tenant_a", "user_a", &context, "role")
            .await?
            .is_empty()
    );
    ensure!(
        !denied
            .navigation("tenant_a", "user_a", &context, "documents")
            .await?
            .is_empty()
    );
    let unavailable = service(AuthorizationDecision::Fail);
    ensure!(
        unavailable
            .navigation("tenant_a", "user_a", &context, "role")
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn discovery_requires_both_pipeline_and_event_visibility() -> Result<()>
{
    for search in [
        service(AuthorizationDecision::Deny),
        with_auth(Arc::new(EntityOnlyAuthorization)),
    ] {
        let candidates = search
            .visible_report_candidates(
                ("tenant_a", "user_a"),
                &QueryContext::default(),
                "pipeline",
                "step",
                None,
                32,
            )
            .await?;
        ensure!(candidates.is_empty());
    }
    let candidates = service(AuthorizationDecision::Allow)
        .visible_report_candidates(
            ("tenant_a", "user_a"),
            &QueryContext::default(),
            "pipeline",
            "step",
            None,
            32,
        )
        .await?;
    ensure!(candidates.len() == 1);
    Ok(())
}
