use anyhow::{Result, ensure};
use tokio::sync::Barrier;

use super::super::{
    CommitGuard, Instance, InstanceScope, InstanceStore, PgInstanceStore,
};
use super::fixture::{ExpectedPrevious, Guard, create, sample_scope, update};

struct HoldWriters {
    entered: Barrier,
    release: Barrier,
}

#[async_trait::async_trait]
impl CommitGuard for HoldWriters {
    async fn recheck(&self, previous: Option<&Instance>) -> Result<()> {
        ensure!(previous.is_none());
        self.entered.wait().await;
        self.release.wait().await;
        Ok(())
    }
}

/// Hold every admission slot open while a separate read verifies the pool
/// still has capacity and a fifth writer fails before entering a transaction.
pub(super) async fn assert_pool_headroom(
    store: &PgInstanceStore,
) -> Result<()> {
    let guard = HoldWriters {
        entered: Barrier::new(5),
        release: Barrier::new(5),
    };
    let write = || async {
        let scope = sample_scope();
        store.commit(&scope, &create(&scope), &guard).await
    };
    let probe = async {
        guard.entered.wait().await;
        let scope = sample_scope();
        let command = create(&scope);
        ensure!(
            store
                .get(&scope, &command.instance.instance_id)
                .await?
                .is_none()
        );
        let rejected = store.commit(&scope, &command, &Guard(true)).await;
        guard.release.wait().await;
        ensure!(rejected.is_err());
        Ok::<(), anyhow::Error>(())
    };
    tokio::time::timeout(std::time::Duration::from_secs(10), async {
        tokio::try_join!(write(), write(), write(), write(), probe)
    })
    .await??;
    Ok(())
}

pub(super) async fn assert_concurrency(
    store: &PgInstanceStore,
    scope: &InstanceScope,
    original: &Instance,
) -> Result<()> {
    let first = update(original);
    let mut second = update(original);
    second.instance.body.fields.clear();
    let (left, right) = tokio::join!(
        store.commit(scope, &first, &Guard(true)),
        store.commit(scope, &second, &Guard(true))
    );
    ensure!(left.is_ok() != right.is_ok());
    let winner = left.or(right)?;
    ensure!(
        store.get(scope, &winner.instance_id).await? == Some(winner.clone())
    );
    let mut migrate = update(&winner);
    migrate.migrate_from = Some(winner.definition.clone());
    migrate.instance.definition.generation = "e".repeat(32);
    migrate.instance.definition.sha256 = "d".repeat(64);
    let migrated = store
        .commit(scope, &migrate, &ExpectedPrevious(&winner))
        .await?;
    let replay = if winner == first.instance {
        &first
    } else {
        &second
    };
    ensure!(
        store
            .commit(scope, replay, &ExpectedPrevious(&migrated))
            .await? ==
            winner
    );
    let mut stale = winner.definition.clone();
    stale.sha256 = "f".repeat(64);
    migrate.migrate_from = Some(stale);
    ensure!(store.commit(scope, &migrate, &Guard(true)).await.is_err());
    let mut retire = update(&migrated);
    retire.instance.state = "retired".into();
    let retired = store.commit(scope, &retire, &Guard(true)).await?;
    ensure!(
        store
            .commit(scope, &update(&retired), &Guard(true))
            .await
            .is_err()
    );
    Ok(())
}
