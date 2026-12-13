#[tokio::test]
async fn lease_renewal_failure_cancels_indexing_and_releases_its_lock()
-> anyhow::Result<()> {
    let lock = tokio::sync::Mutex::new(());
    let locked = tokio::sync::Notify::new();
    let operation = async {
        let _guard = lock.lock().await;
        locked.notify_one();
        std::future::pending::<anyhow::Result<()>>().await
    };
    let renew = || async {
        locked.notified().await;
        anyhow::bail!("Lease revoked")
    };
    let result = tokio::time::timeout(
        std::time::Duration::from_secs(1),
        super::with_lease_renewal(operation, renew),
    )
    .await?;
    assert_eq!(
        result.err().map(|error| error.to_string()).as_deref(),
        Some("Lease revoked")
    );
    assert!(lock.try_lock().is_ok());
    Ok(())
}

#[tokio::test]
async fn lease_renewal_keeps_polling_the_transaction_that_owns_its_lock()
-> anyhow::Result<()> {
    let lock = tokio::sync::Mutex::new(());
    let locked = tokio::sync::Notify::new();
    let renewing = tokio::sync::Notify::new();
    let operation = async {
        let guard = lock.lock().await;
        locked.notify_one();
        renewing.notified().await;
        tokio::task::yield_now().await;
        drop(guard);
        Ok(())
    };
    let renew = || async {
        locked.notified().await;
        renewing.notify_one();
        let _guard = lock.lock().await;
        Ok(())
    };
    tokio::time::timeout(
        std::time::Duration::from_secs(1),
        super::with_lease_renewal(operation, renew),
    )
    .await??;
    Ok(())
}
