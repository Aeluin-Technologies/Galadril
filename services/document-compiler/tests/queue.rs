//! Durable queue transitions fence concurrent workers and survive restarts.
#[path = "../src/domain.rs"]
pub mod domain;
#[path = "../src/ports.rs"]
pub mod ports;
#[path = "../src/adapters/queue.rs"]
pub mod queue;
use anyhow::Context;
use domain::NewJob;
use queue::Queue;

fn job(id: char, tenant: &str) -> NewJob {
    NewJob {
        id: id.to_string().repeat(64),
        tenant: tenant.into(),
        actor: "actor".into(),
        generation: "generation".into(),
        fingerprint: id.to_string().repeat(64),
        capability: "a".repeat(64),
        template_id: "c".repeat(32),
        template_version: "d".repeat(64),
    }
}

#[test]
fn leases_are_atomic_and_stale_workers_cannot_publish() -> anyhow::Result<()> {
    let directory = tempfile::tempdir()?;
    let path = directory.path().join("queue.db");
    let mut first = Queue::open(&path)?;
    let mut second = Queue::open(&path)?;
    first.enqueue(&job('a', "tenant"), 0)?;
    let lease = first
        .claim(0)?
        .ok_or_else(|| anyhow::anyhow!("Missing work"))?;
    assert!(second.claim(0)?.is_none());
    assert_eq!(lease.lease_until, 90_000);
    assert!(second.claim(lease.lease_until)?.is_none());
    let replacement = second
        .claim(lease.lease_until + 1)?
        .ok_or_else(|| anyhow::anyhow!("Missing recovered work"))?;
    assert!(!first.finish(&lease, "completed", "")?);
    assert!(second.finish(&replacement, "completed", "")?);
    assert_eq!(first.get("tenant", &lease.id)?.status, "completed");
    Ok(())
}

#[test]
fn an_unrepresentable_claim_leaves_queued_work_available() -> anyhow::Result<()>
{
    let directory = tempfile::tempdir()?;
    let mut queue = Queue::open(directory.path().join("queue.db"))?;
    let item = job('f', "tenant");
    queue.enqueue(&item, 0)?;

    let latest_claim = i64::MAX - 90_000;
    let error = queue
        .claim(latest_claim + 1)
        .err()
        .context("Accepted a claim without a representable deadline")?;
    assert_eq!(error.to_string(), "Compilation lease deadline out of range");
    let pending = queue.get(&item.tenant, &item.id)?;
    assert_eq!(pending.status, "queued");
    assert_eq!(pending.attempts, 0);
    assert!(pending.lease.is_empty());
    assert_eq!(pending.lease_until, 0);

    let lease = queue.claim(latest_claim)?.context("Missing valid claim")?;
    assert_eq!(lease.lease_until, i64::MAX);
    assert_eq!(lease.attempts, 1);
    assert!(queue.claim(i64::MAX)?.is_none());
    Ok(())
}

#[test]
fn an_unrepresentable_replay_preserves_the_previous_lease()
-> anyhow::Result<()> {
    let directory = tempfile::tempdir()?;
    let path = directory.path().join("queue.db");
    let mut initial = Queue::open(&path)?;
    let item = job('f', "tenant");
    initial.enqueue(&item, 0)?;
    let original = initial.claim(0)?.context("Missing original lease")?;
    drop(initial);

    let mut recovered = Queue::open(&path)?;
    assert!(recovered.claim(-1)?.is_none());
    assert!(recovered.claim(original.lease_until)?.is_none());
    assert!(recovered.claim(i64::MAX).is_err());
    let persisted = recovered.get(&item.tenant, &item.id)?;
    assert_eq!(persisted.lease, original.lease);
    assert_eq!(persisted.lease_until, original.lease_until);
    assert_eq!(persisted.attempts, original.attempts);
    assert_eq!(persisted.status, original.status);
    assert_eq!(persisted.failure, original.failure);

    let replay = recovered
        .claim(original.lease_until + 1)?
        .context("Missing replay lease")?;
    assert_eq!(replay.lease_until, 180_001);
    assert!(!recovered.finish(&original, "completed", "")?);
    assert!(recovered.finish(&replay, "completed", "")?);
    Ok(())
}

#[test]
fn restart_idempotence_tenant_isolation_and_cancellation_are_durable()
-> anyhow::Result<()> {
    let directory = tempfile::tempdir()?;
    let path = directory.path().join("queue.db");
    let item = job('b', "tenant");
    let mut queue = Queue::open(&path)?;
    queue.enqueue(&item, 0)?;
    queue.enqueue(&item, 0)?;
    let mut conflict = job('b', "tenant");
    conflict.fingerprint = "c".repeat(64);
    assert!(queue.enqueue(&conflict, 0).is_err());
    assert!(queue.get("other", &item.id).is_err());
    let lease = queue
        .claim(0)?
        .ok_or_else(|| anyhow::anyhow!("Missing work"))?;
    drop(queue);
    let mut recovered = Queue::open(&path)?;
    recovered.cancel("tenant", &item.id)?;
    assert!(!recovered.finish(&lease, "completed", "")?);
    assert_eq!(recovered.get("tenant", &item.id)?.status, "cancelled");
    Ok(())
}

#[test]
fn competing_controllers_claim_one_job_without_lock_errors()
-> anyhow::Result<()> {
    let directory = tempfile::tempdir()?;
    let path = directory.path().join("queue.db");
    Queue::open(&path)?.enqueue(&job('c', "tenant"), 0)?;
    let barrier = std::sync::Arc::new(std::sync::Barrier::new(2));
    let mut threads = Vec::new();
    for _ in 0..2 {
        let mut queue = Queue::open(&path)?;
        let barrier = std::sync::Arc::clone(&barrier);
        threads.push(std::thread::spawn(move || {
            barrier.wait();
            queue.claim(0)
        }));
    }
    let mut claimed = 0;
    for thread in threads {
        if thread
            .join()
            .map_err(|_| anyhow::anyhow!("Queue thread panicked"))??
            .is_some()
        {
            claimed += 1;
        }
    }
    assert_eq!(claimed, 1);
    Ok(())
}

#[test]
fn artifact_retention_is_seven_days_and_does_not_delete_running_jobs()
-> anyhow::Result<()> {
    let directory = tempfile::tempdir()?;
    let mut queue = Queue::open(directory.path().join("queue.db"))?;
    queue.enqueue(&job('d', "tenant"), 0)?;
    let completed = queue
        .claim(0)?
        .ok_or_else(|| anyhow::anyhow!("Missing job"))?;
    queue.finish(&completed, "completed", "")?;
    queue.enqueue(&job('e', "tenant"), 0)?;
    let running = queue
        .claim(0)?
        .ok_or_else(|| anyhow::anyhow!("Missing running job"))?;
    let deadline = 7 * 24 * 60 * 60 * 1000;
    assert!(queue.expired(deadline - 1)?.is_empty());
    let expired = queue.expired(deadline)?;
    assert_eq!(expired.len(), 1);
    assert_eq!(
        expired.first().map(|job| job.id.as_str()),
        Some(completed.id.as_str())
    );
    queue.forget(&completed)?;
    assert!(queue.get("tenant", &completed.id).is_err());
    queue.forget(&running)?;
    assert_eq!(queue.get("tenant", &running.id)?.status, "running");
    Ok(())
}

#[test]
fn reopening_waits_for_existing_wal_lock() -> anyhow::Result<()> {
    use std::sync::mpsc::{RecvTimeoutError, sync_channel};
    use std::time::Duration;

    use anyhow::Context;
    use diesel::Connection;
    use diesel::connection::SimpleConnection;
    use diesel_libsql::LibSqlConnection;

    let directory = tempfile::tempdir()?;
    let path = directory.path().join("queue.db");
    let item = job('f', "tenant");
    Queue::open(&path)?.enqueue(&item, 7)?;

    let filename = path.to_str().context("Queue path must be UTF-8")?;
    let mut existing = LibSqlConnection::establish(filename)?;
    existing.batch_execute(
        "PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE; \
         UPDATE compilation_jobs SET created_at=created_at; COMMIT",
    )?;
    let (opening, started) = sync_channel(1);
    let (settled, outcome) = sync_channel(1);
    let recovered = std::thread::scope(|scope| {
        let path = &path;
        let tenant = item.tenant.as_str();
        let id = item.id.as_str();
        scope.spawn(move || {
            assert!(opening.send(()).is_ok(), "Open observer dropped");
            let result =
                Queue::open(path).and_then(|mut queue| queue.get(tenant, id));
            assert!(
                settled.send(result).is_ok(),
                "Open result observer dropped"
            );
        });
        started.recv()?;

        // A live exclusive connection models the lock held by the previous
        // process during its last WAL checkpoint.
        let first = outcome.recv_timeout(Duration::from_millis(100));
        drop(existing);
        match first {
            Ok(result) => result,
            Err(RecvTimeoutError::Timeout) => {
                outcome.recv_timeout(Duration::from_secs(5))?
            },
            Err(error) => Err(error.into()),
        }
    })?;
    assert_eq!(recovered.id, item.id);
    assert_eq!(recovered.status, "queued");
    assert_eq!(recovered.created_at, 7);
    let invalid = Queue::open(directory.path())
        .err()
        .context("Accepted a directory as a queue file")?;
    assert!(
        invalid
            .downcast_ref::<diesel::result::ConnectionError>()
            .is_some()
    );
    Ok(())
}
