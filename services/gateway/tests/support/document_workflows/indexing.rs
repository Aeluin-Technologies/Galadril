use super::*;

#[tokio::test]
async fn lexical_only_publishes_without_enrichment_or_retries() -> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let retrieval = retrieval.with_lexical_only(true);
    retrieval
        .index_job(TENANT, &job(false, "text/plain"), None)
        .await?;
    let calls = journal.drain()?;
    assert!(
        calls
            .iter()
            .any(|call| matches!(call, Call::Parse { private: false }))
    );
    assert!(
        calls
            .iter()
            .any(|call| matches!(call, Call::Stage(_, _, None)))
    );
    assert!(!calls.iter().any(|call| matches!(
        call,
        Call::Checkpoint(_) | Call::Extract(_) | Call::Embed(_, _)
    )));
    assert_eq!(calls.last(), Some(&Call::Publish(None, Vec::new())));
    Ok(())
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
    job.profiles = vec![PROFILE.into()];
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
