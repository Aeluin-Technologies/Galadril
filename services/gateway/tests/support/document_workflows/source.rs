use super::*;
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
    job.profiles = vec!["b".repeat(64)];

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
async fn revoked_owner_cannot_read_or_embed_a_queued_source() -> Result<()> {
    let (mut retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    retrieval.authorization =
        TestAuthorization::new(AuthorizationDecision::Deny);
    assert!(
        retrieval
            .index_job(TENANT, &job(false, "text/plain"), None)
            .await
            .is_err()
    );
    assert!(journal.drain()?.is_empty());
    Ok(())
}

#[tokio::test]
async fn unavailable_profiles_never_admit_inference() -> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    assert!(
        retrieval
            .query_embedding(TENANT, "evidence", Some(&"0".repeat(64)))
            .await
            .is_err()
    );
    assert!(
        retrieval
            .query_embedding("other", "evidence", Some(PROFILE))
            .await
            .is_err()
    );
    assert!(journal.drain()?.is_empty());
    Ok(())
}

#[tokio::test]
async fn stale_ingestion_contract_cannot_reach_the_document_parser()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    for pin in [serde_json::Value::Null, json!("changed")] {
        let mut queued = job(false, "text/plain");
        queued
            .file
            .data
            .as_object_mut()
            .context("missing record")?
            .insert("uploadPolicy".into(), pin);
        assert!(retrieval.index_job(TENANT, &queued, None).await.is_err());
        assert!(journal.drain()?.is_empty());
    }
    Ok(())
}

#[tokio::test]
async fn project_access_cannot_be_inferred_from_the_indexing_lease()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let mut queued = job(false, "text/plain");
    queued.file.project_id = Some("project".into());
    assert!(retrieval.index_job(TENANT, &queued, None).await.is_err());
    assert!(journal.drain()?.is_empty());
    Ok(())
}
