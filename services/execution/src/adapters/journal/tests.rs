//! Exercise exclusive ownership, cancellation fences and replay on real disk.
use std::fs::write;
use std::sync::Arc;

use anyhow::{Context, Result};
use tokio::task::JoinSet;
use uuid::Uuid;

use super::{Denials, Journal};
use crate::application::{Persistence, Revocation};
use crate::domain::{Budget, Policy, Profile, Slot, Termination, Ticket};

fn capacity() -> Budget {
    Budget {
        cpu_millis: 500,
        memory_bytes: 536870912,
        scratch_bytes: 0,
    }
}

fn policy() -> Policy {
    Policy {
        per_service: 2,
        per_tenant: 1,
        capacity: capacity(),
        slots: (0..2)
            .map(|id| Slot {
                name: format!("slot-{id}"),
                service: "gateway".into(),
                profile: Profile::Verdict,
                artifact: [1; 32],
                budget: capacity(),
            })
            .collect(),
    }
}

fn action() -> Ticket {
    Ticket {
        id: Uuid::new_v4(),
        service: "gateway".into(),
        tenant: "tenant".into(),
        profile: Profile::Verdict,
        artifact: [1; 32],
        authorization: [3; 32],
        input: [5; 32],
        demand: capacity(),
        expires: 1_000,
    }
}

#[tokio::test]
async fn concurrent_dispatch_and_refund_remain_exclusive_across_restart()
-> Result<()> {
    let dir = tempfile::tempdir()?;
    let (store, _) = Journal::open(dir.path(), policy())?;
    assert!(Journal::open(dir.path(), policy()).is_err());
    let store = Arc::new(store);
    let mut tasks = JoinSet::new();
    for index in 0..32 {
        let copy = Arc::clone(&store);
        let mut ticket = action();
        ticket.tenant = format!("tenant-{index}");
        tasks.spawn(async move {
            let lease = copy.reserve(&ticket, 1).await?;
            Ok::<_, anyhow::Error>((ticket, lease))
        });
    }
    let mut winners = Vec::new();
    while let Some(join) = tasks.join_next().await {
        if let Ok(winner) = join? {
            winners.push(winner);
        }
    }
    assert_eq!(winners.len(), 1);
    let (ticket, lease) = winners.pop().context("missing winner")?;
    store.begin(&lease, &ticket, 2).await?;
    drop(store);
    let (store, pending) = Journal::open(dir.path(), policy())?;
    assert_eq!(pending.len(), 1);
    let resumed = pending.first().context("missing live lease")?;
    assert_eq!(resumed.id, lease.id);
    assert_eq!(resumed.slot, lease.slot);
    assert_eq!(resumed.tenant, lease.tenant);
    assert!(resumed.is_running());
    assert!(store.begin(resumed, &ticket, 3).await.is_err());
    assert!(store.reserve(&action(), 3).await.is_err());
    let proof = Termination {
        id: lease.id,
        reaped: true,
        empty: true,
        disposed: true,
    };
    assert!(
        store
            .finish(
                &lease,
                Termination {
                    disposed: false,
                    ..proof
                }
            )
            .await
            .is_err()
    );
    let (first, second) =
        tokio::join!(store.finish(&lease, proof), store.finish(&lease, proof));
    assert_ne!(first.is_ok(), second.is_ok());
    drop(store);
    let (store, pending) = Journal::open(dir.path(), policy())?;
    assert!(pending.is_empty());
    assert!(store.reserve(&ticket, 3).await.is_err());
    let next = store.reserve(&action(), 3).await?;
    assert_ne!(lease.id, next.id);
    assert!(store.finish(&next, proof).await.is_err());
    Ok(())
}

#[tokio::test]
async fn revocation_between_admission_and_start_survives_snapshot_rollback()
-> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("denials.json");
    let ticket = action();
    let (store, _) = Journal::open(dir.path(), policy())?;
    let denials = Denials(path.clone(), Arc::new(store));
    assert!(denials.check(&ticket, 1).await.is_err());
    write(&path, b"[]")?;
    denials.check(&ticket, 1).await?;
    let lease = denials.1.reserve(&ticket, 1).await?;
    write(&path, serde_json::to_vec(&[ticket.authorization])?)?;
    assert!(denials.check(&ticket, 2).await.is_err());
    assert!(denials.1.begin(&lease, &ticket, 2).await.is_err());
    drop(denials);
    write(&path, b"[]")?;
    let (store, _) = Journal::open(dir.path(), policy())?;
    let denials = Denials(path, Arc::new(store));
    assert!(denials.check(&action(), 3).await.is_err());
    assert!(denials.1.begin(&lease, &ticket, 3).await.is_err());
    drop(denials);
    write(dir.path().join("ledger.json"), b"{")?;
    assert!(Journal::open(dir.path(), policy()).is_err());
    Ok(())
}

#[tokio::test]
async fn lost_ledger_cannot_reinitialize_a_live_authority() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let (store, _) = Journal::open(dir.path(), policy())?;
    store.reserve(&action(), 1).await?;
    drop(store);
    std::fs::rename(
        dir.path().join("ledger.json"),
        dir.path().join("missing"),
    )?;
    assert!(Journal::open(dir.path(), policy()).is_err());
    Ok(())
}

#[tokio::test]
async fn saturated_revocations_cannot_be_forgotten_by_a_shorter_snapshot()
-> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("revoked.json");
    let (store, _) = Journal::open(dir.path(), policy())?;
    let denials = Denials(path.clone(), Arc::new(store));
    let snapshots: Vec<_> = (0_u32..4097)
        .map(|id| galadril_execution_protocol::digest(&id.to_le_bytes()))
        .collect();
    write(&path, serde_json::to_vec(&snapshots)?)?;
    assert!(denials.check(&action(), 1).await.is_err());
    drop(denials);
    write(&path, b"[]")?;
    let (store, _) = Journal::open(dir.path(), policy())?;
    let denials = Denials(path, Arc::new(store));
    assert!(denials.check(&action(), 2).await.is_err());
    Ok(())
}

/// An unknown ledger field must not be silently discarded during recovery.
#[test]
fn recovery_rejects_an_unrecognized_ledger_schema() -> Result<()> {
    let dir = tempfile::tempdir()?;
    drop(Journal::open(dir.path(), policy())?);
    let path = dir.path().join("ledger.json");
    let mut value: serde_json::Value = super::read(&path)?;
    value
        .as_object_mut()
        .context("missing ledger")?
        .insert("unexpected".into(), serde_json::json!(true));
    write(path, serde_json::to_vec(&value)?)?;
    assert!(Journal::open(dir.path(), policy()).is_err());
    Ok(())
}
