use std::time::Duration;

use anyhow::{Result, ensure};
use galadril_ontology::instance::{Instance, valid_instance_id};
use sqlx::types::Json;
use sqlx::{Postgres, Transaction};

use super::super::connection::Database;
use super::{ledger, links};
use crate::application::ports::instances::{
    CommitGuard, Conflict, InstanceCommit, InstanceQuery, InstanceScope,
    InstanceStore, Origin,
};

#[cfg(test)]
#[path = "../../../../../tests/support/gol_instances/mod.rs"]
mod tests;

/// Gateway adapter over the shared tenant-aware PostgreSQL pool.
pub struct PgInstanceStore {
    database: Database,
    writers: tokio::sync::Semaphore,
}

impl PgInstanceStore {
    pub fn new(database: Database) -> Self {
        // Admission may re-read endpoint permissions and Library records.
        // Leave capacity in the ten-connection Gateway pool.
        Self {
            database,
            writers: tokio::sync::Semaphore::new(4),
        }
    }
}

/// Install every RLS dimension locally, including for archive materialization.
pub(crate) async fn scoped_transaction(
    database: &Database,
    scope: &InstanceScope,
) -> Result<Transaction<'static, Postgres>> {
    let mut tx = database.tenant(&scope.tenant_id).await?;
    sqlx::query(
        "SELECT set_config('app.gol_owner',$1,true),
                set_config('app.gol_workspace',$2,true),
                set_config('app.gol_capability',$3,true),
                set_config('app.gol_installation',$4,true),
                set_config('statement_timeout','5s',true)",
    )
    .bind(&scope.owner_id)
    .bind(&scope.workspace_id)
    .bind(&scope.capability_id)
    .bind(&scope.installation_id)
    .execute(&mut *tx)
    .await?;
    Ok(tx)
}

/// Hold the server-resolved source revision through the destination commit.
/// Only the two release coordinates change. Tenant, owner and workspace never
/// change and no payload is selected. Errors roll the whole transaction back.
async fn lock_source(
    tx: &mut Transaction<'_, Postgres>,
    destination: &InstanceScope,
    source: &crate::application::ports::instances::ImportReceipt,
) -> Result<()> {
    let select = "SELECT set_config('app.gol_capability',$1,true),
                         set_config('app.gol_installation',$2,true)";
    sqlx::query(select)
        .bind(&source.selection.capability_id)
        .bind(&source.installation_id)
        .execute(&mut **tx)
        .await?;
    let head: Option<i64> = sqlx::query_scalar(
        "SELECT revision FROM gol_instance_heads WHERE instance_id=$1 AND active FOR SHARE"
    )
    .bind(&source.selection.instance_id)
    .fetch_optional(&mut **tx)
    .await?;
    ensure!(
        head == Some(i64::try_from(source.selection.expected_revision)?),
        Conflict
    );
    sqlx::query(select)
        .bind(&destination.capability_id)
        .bind(&destination.installation_id)
        .execute(&mut **tx)
        .await?;
    Ok(())
}

#[async_trait::async_trait]
impl InstanceStore for PgInstanceStore {
    async fn origin(
        &self,
        scope: &InstanceScope,
        row: &Instance,
    ) -> Result<Origin> {
        let mut tx = scoped_transaction(&self.database, scope).await?;
        // Before project writers were introduced, every record was personal.
        let (writer, request): (String, String) = sqlx::query_as(
            "SELECT COALESCE(writer_id, owner_id), request_id
             FROM gol_instance_revisions
             WHERE instance_id=$1 AND revision=$2 AND payload=$3",
        )
        .bind(&row.instance_id)
        .bind(i64::try_from(row.revision)?)
        .bind(Json(row))
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(Origin { writer, request })
    }

    async fn publish_knowledge(
        &self,
        projection: crate::application::ports::instances::Projection<'_>,
        access: &dyn CommitGuard,
    ) -> Result<[u8; 32]> {
        static CAPACITY: tokio::sync::Semaphore =
            tokio::sync::Semaphore::const_new(2);
        let _slot = CAPACITY.try_acquire()?;
        tokio::time::timeout(
            Duration::from_secs(30),
            super::knowledge::publish(&self.database, projection, access),
        )
        .await?
    }

    async fn get(
        &self,
        scope: &InstanceScope,
        id: &str,
    ) -> Result<Option<Instance>> {
        let mut tx = scoped_transaction(&self.database, scope).await?;
        let row: Option<Json<Instance>> = sqlx::query_scalar(
            "SELECT payload FROM gol_instance_heads JOIN gol_instance_revisions
             USING (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,revision)
             WHERE instance_id=$1",
        )
        .bind(id)
        .fetch_optional(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(row.map(|Json(value)| value))
    }

    async fn revisions(
        &self,
        scope: &InstanceScope,
        id: &str,
        first: u64,
        last: u64,
    ) -> Result<Vec<Instance>> {
        ensure!(
            first > 0 && last.checked_sub(first).is_some_and(|span| span < 16),
            "Invalid evidence interval"
        );
        let mut tx = scoped_transaction(&self.database, scope).await?;
        let rows: Vec<Json<Instance>> = sqlx::query_scalar(
            "SELECT payload FROM gol_instance_revisions
             WHERE instance_id=$1 AND revision BETWEEN $2 AND $3
             ORDER BY revision LIMIT 16",
        )
        .bind(id)
        .bind(i64::try_from(first)?)
        .bind(i64::try_from(last)?)
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows.into_iter().map(|Json(row)| row).collect())
    }

    async fn search(
        &self,
        scope: &InstanceScope,
        query: &InstanceQuery,
    ) -> Result<Vec<Instance>> {
        ensure!((1..=64).contains(&query.limit), "Invalid page size");
        let mut tx = scoped_transaction(&self.database, scope).await?;
        // JSON containment alone would accept subsets of arrays/objects.
        let rows: Vec<Json<Instance>> = sqlx::query_scalar(
            "SELECT payload FROM gol_instance_heads h JOIN gol_instance_revisions
             USING (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,revision)
             WHERE h.active AND h.symbol=$1 AND h.instance_id>$2
               AND ($7::text IS NULL OR h.instance_id=$7)
               AND NOT EXISTS (SELECT FROM jsonb_each($3) AS filter
                   WHERE payload->'body'->'fields'->filter.key IS DISTINCT FROM filter.value)
               AND ($4::text IS NULL OR EXISTS (SELECT FROM gol_instance_links l
                   WHERE l.instance_id=h.instance_id AND l.target_id=$4))
               AND ($5::text IS NULL OR EXISTS (SELECT FROM gol_instance_documents d
                   WHERE d.instance_id=h.instance_id AND d.document_id=$5))
             ORDER BY h.instance_id LIMIT $6",
        )
        .bind(&query.symbol)
        .bind(query.after.as_deref().unwrap_or_default())
        .bind(Json(&query.fields))
        .bind(&query.related_to)
        .bind(&query.document_id)
        .bind(i64::from(query.limit))
        .bind(&query.instance_id)
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows.into_iter().map(|Json(value)| value).collect())
    }

    async fn migrate(
        &self,
        scope: &InstanceScope,
        commands: &[InstanceCommit],
        guard: &dyn CommitGuard,
    ) -> Result<()> {
        let _writer = self.writers.try_acquire()?;
        let mut tx = scoped_transaction(&self.database, scope).await?;
        tokio::time::timeout(
            Duration::from_secs(15),
            super::migration::apply(&mut tx, scope, commands, guard),
        )
        .await??;
        tx.commit().await?;
        Ok(())
    }

    async fn commit(
        &self,
        scope: &InstanceScope,
        command: &InstanceCommit,
        guard: &dyn CommitGuard,
    ) -> Result<Instance> {
        ensure!(valid_instance_id(&command.request_id), "Invalid request ID");
        let _writer = self.writers.try_acquire()?;
        let mut tx = scoped_transaction(&self.database, scope).await?;
        let fresh = ledger::append(&mut tx, scope, command).await?;
        let prior =
            ledger::lock_head(&mut tx, &command.instance.instance_id).await?;
        if fresh {
            ledger::advance(&mut tx, scope, command, prior.as_ref()).await?;
            links::replace(&mut tx, scope, command).await?;
        } else {
            ensure!(prior.is_some(), Conflict);
        }
        if let Some(source) = &command.document_import {
            lock_source(&mut tx, scope, source).await?;
        }
        let previous = prior.as_ref().map(|(Json(instance), _)| instance);
        tokio::time::timeout(Duration::from_secs(5), guard.recheck(previous))
            .await??;
        tx.commit().await?;
        Ok(command.instance.clone())
    }
}
