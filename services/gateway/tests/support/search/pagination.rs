use super::*;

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
        "offset": 0,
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
    let denied = service(AuthorizationDecision::Deny)
        .global_search_page(
            "tenant_a",
            "user_a",
            &context,
            "alpha",
            1,
            Some(cursor),
        )
        .await?;
    ensure!(denied.items.is_empty());
    ensure!(denied.after.is_none());
    Ok(())
}
