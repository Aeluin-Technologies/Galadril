use anyhow::{Result, ensure};

use super::super::{Database, Instance, InstanceScope, scoped_transaction};
use crate::adapters::outbound::database::instance_archives::PgArchiveQueue;
use crate::application::ports::instance_archives::{
    ArchiveQueue, ArchiveWork, Outcome,
};

pub(super) async fn assert_recovery(
    database: Database,
    scope: &InstanceScope,
    original: &Instance,
) -> Result<()> {
    use anyhow::Context;
    use galadril_ontology::archive::instances::{
        ArchiveScope, InstanceArchive,
    };

    let queue = PgArchiveQueue(database);
    ensure!(queue.tenants().await?.contains(&scope.tenant_id));
    let first = queue
        .claim(&scope.tenant_id)
        .await?
        .context("missing archive")?;
    ensure!(&first.scope == scope);
    ensure!(
        matches!(&first.work, ArchiveWork::Publish(item) if item.as_ref() == original)
    );
    ensure!(queue.claim(&scope.tenant_id).await?.is_none());
    ensure!(queue.claim("another_tenant").await?.is_none());

    let mut tx = scoped_transaction(&queue.0, scope).await?;
    sqlx::query(
        "UPDATE gol_instance_archive_schedule SET due_at=statement_timestamp()
         WHERE archive_id=$1::text::uuid",
    )
    .bind(first.object.to_string())
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let retry = queue
        .claim(&scope.tenant_id)
        .await?
        .context("missing retry")?;
    ensure!(first.object == retry.object && first.lease != retry.lease);
    let pin =
        InstanceArchive::revision(&ArchiveScope::from(scope), original)?.pin();
    ensure!(queue.finish(&first, Outcome::Verified(pin)).await.is_err());
    queue.finish(&retry, Outcome::Verified(pin)).await?;
    ensure!(queue.claim(&scope.tenant_id).await?.is_none());
    let mut tx = scoped_transaction(&queue.0, scope).await?;
    let stored: Vec<u8> = sqlx::query_scalar(
        "SELECT pin FROM gol_instance_archives WHERE archive_id=$1::text::uuid",
    )
    .bind(first.object.to_string())
    .fetch_one(&mut *tx)
    .await?;
    ensure!(stored == pin.0);
    tx.commit().await?;
    Ok(())
}
