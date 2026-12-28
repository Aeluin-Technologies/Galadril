use super::*;

#[tokio::test]
async fn structured_and_explicit_search_filter_every_result() -> Result<()> {
    let context = QueryContext::default();
    let allowed = service(AuthorizationDecision::Allow);
    let hits = allowed
        .structured_search(
            "tenant_a",
            "user_a",
            &context,
            StructuredSearchQuery {
                text: Some("alpha"),
                ..StructuredSearchQuery::default()
            },
            10,
        )
        .await?;
    ensure!(hits.len() == 3);
    let embeddings = allowed
        .search_embeddings_explicit(
            "tenant_a",
            "user_a",
            &context,
            EmbeddingSearch {
                text: "alpha",
                modality: Some("text"),
                space_id: Some(fixture()?.space_id()),
                limit: 10,
            },
        )
        .await?;
    ensure!(matches!(embeddings.as_slice(), [embedding]
            if embedding.metadata == serde_json::json!({"source": "verified", "event_id": "event-1"})));

    let events = allowed
        .search_events_explicit(
            "tenant_a",
            "user_a",
            &context,
            Some("changed"),
            None,
            10,
        )
        .await?;
    ensure!(matches!(events.as_slice(), [event]
            if event.properties == serde_json::json!({"value": 2})));

    let denied = service(AuthorizationDecision::Deny);
    ensure!(
        denied
            .global_search("tenant_a", "user_a", &context, "alpha", 10)
            .await?
            .is_empty()
    );
    let unavailable = service(AuthorizationDecision::Fail);
    ensure!(
        unavailable
            .global_search("tenant_a", "user_a", &context, "alpha", 10)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn shared_entity_visibility_never_exposes_foreign_event_evidence()
-> Result<()> {
    let service = with_auth(Arc::new(EntityOnlyAuthorization));
    let context = QueryContext::default();
    let hits = service
        .structured_search(
            "tenant_a",
            "steward",
            &context,
            StructuredSearchQuery {
                text: Some("alpha"),
                ..StructuredSearchQuery::default()
            },
            10,
        )
        .await?;
    ensure!(hits.is_empty(), "foreign event evidence leaked in search");
    ensure!(
        service
            .search_embeddings_explicit(
                "tenant_a",
                "steward",
                &context,
                EmbeddingSearch {
                    text: "alpha",
                    modality: None,
                    space_id: None,
                    limit: 10
                },
            )
            .await?
            .is_empty()
    );
    Ok(())
}

use crate::application::ports::embedding_profiles::EmbeddingUse;
struct ExpiringProfiles(std::sync::atomic::AtomicUsize, EmbeddingUse);

#[async_trait::async_trait]
impl EmbeddingProfiles for ExpiringProfiles {
    async fn profiles(
        &self,
        tenant: &str,
        role: EmbeddingUse,
    ) -> Result<Vec<EmbeddingProfile>> {
        ensure!(role == self.1);
        ensure!(tenant == "tenant_a");
        let previous = self.0.fetch_update(
            std::sync::atomic::Ordering::Relaxed,
            std::sync::atomic::Ordering::Relaxed,
            |n| n.checked_sub(1),
        );
        if previous.is_ok() {
            Ok(vec![fixture()?])
        } else {
            Ok(vec![])
        }
    }
}

#[tokio::test]
async fn revocation_during_inference_or_result_authorization_blocks_release()
-> Result<()> {
    for remaining in [1, 2] {
        let mut search = service(AuthorizationDecision::Allow);
        search.profiles =
            Arc::new(ExpiringProfiles(remaining.into(), EmbeddingUse::Entity));
        let result = search
            .search_embeddings_explicit(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                EmbeddingSearch {
                    text: "alpha",
                    modality: None,
                    space_id: None,
                    limit: 1,
                },
            )
            .await;
        ensure!(
            result
                .is_err_and(|e| e.to_string() == "Embedding approval changed")
        );
    }
    Ok(())
}

#[tokio::test]
async fn incompatible_space_or_modality_never_starts_inference() -> Result<()>
{
    let search = SearchService::new(
        Arc::new(MemoryStates),
        Arc::new(MemorySearch::default()),
        Arc::new(MemoryEmbedding),
        TestAuthorization::new(AuthorizationDecision::Allow),
    );
    let unknown = "a".repeat(64);
    for (space_id, modality) in
        [(Some(unknown.as_str()), None), (None, Some("audio"))]
    {
        let result = search
            .search_embeddings_explicit(
                "tenant_a",
                "user_a",
                &QueryContext::default(),
                EmbeddingSearch {
                    text: "alpha",
                    modality,
                    space_id,
                    limit: 1,
                },
            )
            .await?;
        ensure!(result.is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn evidence_graph_is_bound_to_the_live_text_pair() -> Result<()> {
    use crate::application::usecases::evidence::EvidenceRequest;
    let context = QueryContext::default();
    // Selection, external transfer and release each require a live profile.
    for remaining in [0, 1, 2, 3] {
        let mut search = service(AuthorizationDecision::Allow);
        search.profiles = Arc::new(ExpiringProfiles(
            remaining.into(),
            EmbeddingUse::Document,
        ));
        let result = search
            .evidence(
                "tenant_a",
                "user_a",
                &context,
                EvidenceRequest {
                    filter: crate::domain::evidence::EvidenceFilter {
                        from_ms: 0,
                        until_ms: 1000,
                        originator: None,
                        participant: None,
                        correlation_id: None,
                        document_id: None,
                        ontology_id: None,
                    },
                    query: Some("alpha"),
                    limit: 1,
                    after: None,
                },
            )
            .await;
        match remaining {
            0 => ensure!(result?.engine == "chronology"),
            1 | 2 => {
                ensure!(result.is_err_and(
                    |e| e.to_string() == "Embedding approval changed"
                ))
            },
            _ => ensure!(result?.engine == "hipporag2-official"),
        }
    }
    Ok(())
}
