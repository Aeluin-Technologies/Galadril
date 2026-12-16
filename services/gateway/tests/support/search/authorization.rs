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
