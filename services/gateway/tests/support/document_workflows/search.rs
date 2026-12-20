use super::*;
async fn search_fixture(scope: SearchScope) -> Result<SearchPage> {
    search_with_threshold(scope, 0.).await
}

async fn search_with_threshold(
    scope: SearchScope,
    minimum: f64,
) -> Result<SearchPage> {
    let journal = Arc::new(Journal {
        search: Some(scope),
        ..Journal::default()
    });
    let agent = Arc::new(Agent {
        journal: std::sync::Arc::clone(&journal),
        parse_revision: "",
        parse_warnings: Vec::new(),
        extraction_issue: None,
        embedding_profile: Some(PROFILE),
    });
    let retrieval = DocumentRetrieval::new(
        Box::new(Arc::clone(&journal)),
        agent,
        std::sync::Arc::clone(&journal) as _,
        TestAuthorization::new(AuthorizationDecision::Allow),
        std::sync::Arc::clone(&journal) as _,
        Arc::new(crate::application::ports::upload_journal::fixture::Policy),
    );
    let input = SearchInput::parse(json!({
        "query": SEARCH_QUERY,
        "minRelevance":minimum,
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

#[tokio::test]
async fn registry_preference_survives_addition_of_a_lower_digest() -> Result<()>
{
    struct Rollout(Vec<EmbeddingProfile>);
    #[async_trait::async_trait]
    impl EmbeddingProfiles for Rollout {
        async fn profiles(
            &self,
            tenant: &str,
            role: crate::application::ports::embedding_profiles::EmbeddingUse,
        ) -> Result<Vec<EmbeddingProfile>> {
            anyhow::ensure!(matches!(role,crate::application::ports::embedding_profiles::EmbeddingUse::Document));
            ensure!(tenant == TENANT, "Invalid tenant");
            Ok(self.0.clone())
        }
    }
    let (mut retrieval, _) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let current = fixture_profile(1, "r1")?;
    let next = (2..=64)
        .map(|id| fixture_profile(1, &format!("r{id}")))
        .collect::<Result<Vec<_>>>()?
        .into_iter()
        .find(|p| p.space_id() < current.space_id())
        .context("No smaller fixture")?;
    retrieval.profiles = Arc::new(Rollout(vec![current.clone(), next]));
    let (selected, _) = retrieval
        .query_embedding(TENANT, SEARCH_QUERY, None)
        .await?;
    assert_eq!(selected, current);
    Ok(())
}

#[tokio::test]
async fn revocation_during_inference_discards_the_response() -> Result<()> {
    use std::sync::atomic::{AtomicUsize, Ordering};
    struct Revoked(AtomicUsize);
    #[async_trait::async_trait]
    impl EmbeddingProfiles for Revoked {
        async fn profiles(
            &self,
            _tenant: &str,
            role: crate::application::ports::embedding_profiles::EmbeddingUse,
        ) -> Result<Vec<EmbeddingProfile>> {
            anyhow::ensure!(matches!(role,crate::application::ports::embedding_profiles::EmbeddingUse::Document));
            Ok(if self.0.fetch_add(1, Ordering::Relaxed) < 2 {
                vec![fixture_profile(1, "r1")?]
            } else {
                Vec::new()
            })
        }
    }
    let (mut retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    retrieval.profiles = Arc::new(Revoked(AtomicUsize::new(0)));
    assert!(
        retrieval
            .query_embedding(TENANT, SEARCH_QUERY, Some(PROFILE))
            .await
            .is_err()
    );
    assert_eq!(
        journal.drain()?,
        [Call::Embed(vec![SEARCH_QUERY.into()], Vec::new())]
    );
    Ok(())
}

#[tokio::test]
async fn missing_ranking_cannot_bypass_an_explicit_threshold() {
    for scope in [
        SearchScope::RankUnavailable,
        SearchScope::Changed,
        SearchScope::OversizedCandidates,
    ] {
        assert!(search_with_threshold(scope, 0.6).await.is_err());
    }
}
