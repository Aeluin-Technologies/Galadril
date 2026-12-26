use anyhow::{Context, Result, ensure};

use super::super::{
    Conflict, Instance, InstanceScope, InstanceStore, PgInstanceStore,
    scoped_transaction,
};
use super::fixture::{Guard, create, id, update};

pub(super) async fn assert_isolation(
    store: &PgInstanceStore,
    scope: &InstanceScope,
    original: &Instance,
) -> Result<()> {
    let unscoped: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM gol_instance_revisions")
            .fetch_one(store.database.system())
            .await?;
    ensure!(unscoped == 0);
    ensure!(
        store.revisions(scope, &original.instance_id, 1, 1).await? ==
            std::slice::from_ref(original)
    );
    ensure!(
        store
            .revisions(scope, &original.instance_id, 1, 17)
            .await
            .is_err()
    );
    ensure!(
        store
            .revisions(scope, &original.instance_id, 0, 1)
            .await
            .is_err()
    );
    for other in [
        InstanceScope {
            tenant_id: "tenant_b".into(),
            ..scope.clone()
        },
        InstanceScope {
            owner_id: "bob".into(),
            ..scope.clone()
        },
        InstanceScope {
            workspace_id: id(),
            ..scope.clone()
        },
        InstanceScope {
            capability_id: "other.plugin".into(),
            ..scope.clone()
        },
        InstanceScope {
            installation_id: id(),
            ..scope.clone()
        },
    ] {
        ensure!(store.get(&other, &original.instance_id).await?.is_none());
        ensure!(
            store
                .revisions(&other, &original.instance_id, 1, 1)
                .await?
                .is_empty()
        );
        let mut own = create(&other);
        own.instance.instance_id.clone_from(&original.instance_id);
        store.commit(&other, &own, &Guard(true)).await?;
    }
    let mut tx = scoped_transaction(&store.database, scope).await?;
    let changed = sqlx::query(
        "UPDATE gol_instance_revisions SET request_id=gen_random_uuid()::text",
    )
    .execute(&mut *tx)
    .await?;
    ensure!(changed.rows_affected() == 0);
    let forged = sqlx::query("UPDATE gol_instance_heads SET owner_id='bob'")
        .execute(&mut *tx)
        .await;
    ensure!(forged.is_err());
    tx.rollback().await?;
    let duplicate = store
        .commit(scope, &create(scope), &Guard(true))
        .await
        .err()
        .context("Duplicate business key accepted")?;
    ensure!(duplicate.is::<Conflict>());
    let mut renamed = update(original);
    renamed.validated.business_key = Some("d".repeat(64));
    ensure!(store.commit(scope, &renamed, &Guard(true)).await.is_err());
    ensure!(
        store.get(scope, &original.instance_id).await?.as_ref() ==
            Some(original)
    );
    Ok(())
}

/// A replay is scoped to the real writer, including in a shared namespace.
pub(super) async fn assert_writer_replay(
    store: &PgInstanceStore,
    scope: &InstanceScope,
) -> Result<()> {
    let mut shared = scope.clone();
    shared.owner_id = format!("project:{}", scope.workspace_id);
    let mut command = create(&shared);
    command.writer_id = "alice".into();
    store.commit(&shared, &command, &Guard(true)).await?;
    store.commit(&shared, &command, &Guard(true)).await?;
    command.writer_id = "bob".into();
    let conflict = store
        .commit(&shared, &command, &Guard(true))
        .await
        .err()
        .context("Cross-writer replay accepted")?;
    ensure!(conflict.is::<Conflict>());
    Ok(())
}
