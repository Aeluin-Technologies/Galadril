use super::*;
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
    resumed.profiles = vec![PROFILE.into()];
    journal.schedule([Ok(None), Ok(Some(resumed))])?;

    assert!(retrieval.tick().await?);
    journal.schedule([Ok(None), Ok(None)])?;
    assert!(!retrieval.tick().await?);
    assert_eq!(
        journal.drain()?,
        [
            Call::Progress(json!("publishing"), 95),
            Call::Publish(Some(PROFILE.into()), Vec::new())
        ]
    );
    Ok(())
}

#[tokio::test]
async fn rotation_requests_a_fresh_revision_without_publishing_old_features()
-> Result<()> {
    let (retrieval, journal) =
        fixture("parser-v1", Vec::new(), None, Some(PROFILE));
    let mut resumed = job(false, "text/plain");
    resumed.units = Some(vec![unit("completed", 0)]);
    resumed.completed.insert("completed".into());
    resumed.profiles = vec!["a".repeat(64)];
    journal.schedule([Ok(Some(resumed)), Ok(None)])?;
    assert!(!retrieval.tick().await?);
    assert_eq!(journal.drain()?, [Call::Failed("profile_changed".into())]);
    Ok(())
}
