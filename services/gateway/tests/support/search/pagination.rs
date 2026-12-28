use super::*;

// Keep the former SQL batch boundary as a regression case.
const SEARCH_BATCH: usize = 32;

fn visible_events(hidden: usize) -> SearchService {
    SearchService::new(
        Arc::new(MemoryStates),
        Arc::new(MemorySearch { hidden }),
        Arc::new(MemoryEmbedding),
        Arc::new(SearchGrants::PublicEvents),
    )
}

#[tokio::test]
async fn hidden_batches_never_consume_visible_event_positions() -> Result<()> {
    let context = QueryContext::default();
    let query = StructuredSearchQuery {
        event_type: Some("projection"),
        ..StructuredSearchQuery::default()
    };
    let baseline = visible_events(0)
        .structured_search_page("tenant_a", "user_a", &context, query, 1, None)
        .await?;
    let cursor = baseline.after.as_deref().context("missing continuation")?;
    let token: Value =
        serde_json::from_slice(&URL_SAFE_NO_PAD.decode(cursor)?)?;
    ensure!(token.get("offset").is_none());
    // A withdrawn prefix must not advance into a different visible page.
    let mut withdrawn = visible_events(0);
    withdrawn.auth = TestAuthorization::new(AuthorizationDecision::Deny);
    ensure!(
        withdrawn
            .structured_search_page(
                "tenant_a",
                "user_a",
                &context,
                query,
                1,
                Some(cursor)
            )
            .await
            .is_err()
    );
    ensure!(
        matches!(baseline.items.as_slice(), [GlobalSearchHit::Event { event_id, .. }] if event_id == "public-a")
    );
    for hidden in [
        1,
        SEARCH_BATCH,
        SEARCH_BATCH + 1,
        2 * SEARCH_BATCH,
        SEARCH_SCAN_LIMIT - 2,
    ] {
        let search = visible_events(hidden);
        let page = search
            .structured_search_page(
                "tenant_a", "user_a", &context, query, 1, None,
            )
            .await?;
        assert_eq!(page.items, baseline.items);
        assert_eq!(page.after, baseline.after);
        let tail = search
            .structured_search_page(
                "tenant_a",
                "user_a",
                &context,
                query,
                1,
                Some(cursor),
            )
            .await?;
        ensure!(
            matches!(tail.items.as_slice(), [GlobalSearchHit::Event { event_id, .. }] if event_id == "public-b")
        );
        ensure!(tail.after.is_none());
        let first = search
            .structured_search("tenant_a", "user_a", &context, query, 1)
            .await?;
        assert_eq!(first, baseline.items);
    }
    Ok(())
}

#[tokio::test]
async fn withdrawn_state_invalidates_event_continuations() -> Result<()> {
    let context = QueryContext::default();
    let query = StructuredSearchQuery {
        entity_id: Some("state-1"),
        event_type: Some("projection"),
        ..StructuredSearchQuery::default()
    };
    let original = service(AuthorizationDecision::Allow);
    // Both events remain readable. Only their preceding state loses access.
    let restricted = visible_events(0);
    for limit in [1, 2] {
        let page = original
            .structured_search_page(
                "tenant_a", "user_a", &context, query, limit, None,
            )
            .await?;
        ensure!(matches!(
            page.items.first(),
            Some(GlobalSearchHit::EntityState { .. })
        ));
        let cursor = page.after.as_deref().context("missing continuation")?;
        let resumed = restricted
            .structured_search_page(
                "tenant_a",
                "user_a",
                &context,
                query,
                1,
                Some(cursor),
            )
            .await;
        ensure!(resumed.is_err(), "continued past a withdrawn state");
    }
    let fresh = restricted
        .structured_search_page("tenant_a", "user_a", &context, query, 2, None)
        .await?;
    ensure!(fresh.items.len() == 2 && fresh.after.is_none());
    Ok(())
}

#[tokio::test]
async fn explicit_limit_counts_only_authorized_events() -> Result<()> {
    let rows = visible_events(SEARCH_BATCH + 1)
        .search_events_explicit(
            "tenant_a",
            "user_a",
            &QueryContext::default(),
            Some("projection"),
            None,
            1,
        )
        .await?;
    ensure!(
        matches!(rows.as_slice(), [row] if row.event_id == "public-a" && row.properties == serde_json::json!({}))
    );
    Ok(())
}

#[tokio::test]
async fn last_scan_slot_can_supply_a_hit_or_lookahead() -> Result<()> {
    let context = QueryContext::default();
    let query = StructuredSearchQuery {
        event_type: Some("projection"),
        ..StructuredSearchQuery::default()
    };
    // Pin the advertised budget independently of the implementation constant.
    let page = visible_events(1_022)
        .structured_search_page("tenant_a", "user_a", &context, query, 1, None)
        .await?;
    ensure!(
        matches!(page.items.as_slice(), [GlobalSearchHit::Event { event_id, .. }]
            if event_id == "public-a")
    );
    ensure!(page.after.is_some());

    // A now occupies slot 1,024. B witnesses overflow and cannot justify
    // either a cursor or a claim that the current page is the last one.
    let search = visible_events(1_023);
    let page = search
        .structured_search_page("tenant_a", "user_a", &context, query, 1, None)
        .await;
    ensure!(
        matches!(page, Err(error) if error.to_string() == "Search scan incomplete")
    );
    let hits = search
        .search_events_explicit(
            "tenant_a",
            "user_a",
            &context,
            query.event_type,
            None,
            1,
        )
        .await?;
    ensure!(matches!(hits.as_slice(), [hit] if hit.event_id == "public-a"));
    Ok(())
}

#[tokio::test]
async fn incomplete_scan_never_fabricates_exhaustion_or_a_cursor() {
    let search = visible_events(SEARCH_SCAN_LIMIT);
    let context = QueryContext::default();
    let query = StructuredSearchQuery {
        event_type: Some("projection"),
        ..StructuredSearchQuery::default()
    };
    assert!(
        search
            .structured_search_page(
                "tenant_a", "user_a", &context, query, 1, None
            )
            .await
            .is_err()
    );
    assert!(
        search
            .search_events_explicit(
                "tenant_a",
                "user_a",
                &context,
                query.event_type,
                None,
                1
            )
            .await
            .is_err()
    );
}

#[tokio::test]
async fn search_pages_resume_across_sources_and_reauthorize() -> Result<()> {
    let allowed = service(AuthorizationDecision::Allow);
    let context = QueryContext::default();
    let first = allowed
        .global_search_page("tenant_a", "user_a", &context, "alpha", 1, None)
        .await?;
    ensure!(first.items.len() == 1);
    ensure!(matches!(
        first.items.first(),
        Some(GlobalSearchHit::EntityState { .. })
    ));
    let cursor = first.after.as_deref().context("Missing next search page")?;
    let decoded: serde_json::Value =
        serde_json::from_slice(&URL_SAFE_NO_PAD.decode(cursor)?)?;
    assert_eq!(decoded.get("phase"), Some(&serde_json::json!(1)));
    let invalid = serde_json::json!({
        "scope": decoded.get("scope").context("Missing cursor scope")?,
        "phase": 3,
        "prefix": null,
    });
    assert!(serde_json::from_value::<SearchCursor>(invalid).is_err());
    let second = allowed
        .global_search_page(
            "tenant_a",
            "user_a",
            &context,
            "alpha",
            1,
            Some(cursor),
        )
        .await?;
    ensure!(matches!(
        second.items.first(),
        Some(GlobalSearchHit::Event { .. })
    ));
    let mut changed: SearchCursor = serde_json::from_slice(
        &URL_SAFE_NO_PAD.decode(
            second
                .after
                .as_deref()
                .context("missing embedding continuation")?,
        )?,
    )?;
    ensure!(changed.profile.as_deref() == Some(fixture()?.space_id()));
    changed.profile = Some("b".repeat(64));
    let stale = URL_SAFE_NO_PAD.encode(serde_json::to_vec(&changed)?);
    ensure!(
        allowed
            .global_search_page(
                "tenant_a",
                "user_a",
                &context,
                "alpha",
                1,
                Some(&stale)
            )
            .await
            .is_err()
    );
    let third = allowed
        .global_search_page(
            "tenant_a",
            "user_a",
            &context,
            "alpha",
            1,
            second.after.as_deref(),
        )
        .await?;
    ensure!(matches!(
        third.items.first(),
        Some(GlobalSearchHit::Embedding { .. })
    ));
    ensure!(third.after.is_none());
    ensure!(
        allowed
            .global_search_page(
                "tenant_a",
                "other",
                &context,
                "alpha",
                1,
                Some(cursor)
            )
            .await
            .is_err()
    );
    ensure!(
        allowed
            .global_search_page(
                "tenant_a",
                "user_a",
                &context,
                "changed",
                1,
                Some(cursor)
            )
            .await
            .is_err()
    );
    let restricted = service(AuthorizationDecision::Deny);
    let revoked = restricted
        .global_search_page(
            "tenant_a",
            "user_a",
            &context,
            "alpha",
            1,
            Some(cursor),
        )
        .await;
    ensure!(revoked.is_err());
    let denied = restricted
        .global_search_page("tenant_a", "user_a", &context, "alpha", 1, None)
        .await?;
    ensure!(denied.items.is_empty());
    ensure!(denied.after.is_none());
    Ok(())
}
