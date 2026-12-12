//! Recover a leased projection without holding a PostgreSQL connection
//! during object storage I/O. Only committed revisions can be claimed.

use anyhow::{Result, ensure};
use galadril_ontology::instance::Instance;
use sqlx::types::Json;
use uuid::Uuid;

use super::connection::Database;
use super::gol_instances::scoped_transaction;
use crate::application::ports::instance_archives::{
    ArchiveQueue, ArchiveWork, Claim, Outcome,
};
use crate::application::ports::instances::InstanceScope;

pub(crate) struct PgArchiveQueue(pub Database);

impl PgArchiveQueue {
    /// Scope discovery requires a live reservation on this exact row.
    async fn reserve(
        &self,
        tenant: &str,
    ) -> Result<Option<(Uuid, Uuid, InstanceScope, bool)>> {
        let mut tx = self.0.tenant(tenant).await?;
        let row: Option<(String, String)> = sqlx::query_as(
            "WITH next_job AS (
                 SELECT tenant_id, archive_id FROM gol_instance_archive_schedule
                 WHERE tenant_id=$1 AND due_at <= statement_timestamp()
                 ORDER BY due_at, archive_id LIMIT 1 FOR UPDATE SKIP LOCKED
             )
             UPDATE gol_instance_archive_schedule s
             SET lease=gen_random_uuid(), due_at=clock_timestamp()+interval '60 seconds'
             FROM next_job n
             WHERE s.tenant_id=n.tenant_id AND s.archive_id=n.archive_id
             RETURNING s.archive_id::text, s.lease::text",
        )
        .bind(tenant)
        .fetch_optional(&mut *tx)
        .await?;
        let Some((id, lease)) = row else {
            tx.commit().await?;
            return Ok(None);
        };

        sqlx::query("SELECT set_config('app.gol_archive_claim',$1,true)")
            .bind(&lease)
            .execute(&mut *tx)
            .await?;
        let (owner_id, workspace_id, capability_id, installation_id, retired) =
            sqlx::query_as::<_, (String, String, String, String, bool)>(
                "SELECT owner_id, workspace_id, capability_id, installation_id, retired
                 FROM gol_instance_archives WHERE tenant_id=$1 AND archive_id=$2::text::uuid",
            )
            .bind(tenant)
            .bind(&id)
            .fetch_one(&mut *tx)
            .await?;
        tx.commit().await?;
        let scope = InstanceScope {
            tenant_id: tenant.into(),
            owner_id,
            workspace_id,
            capability_id,
            installation_id,
        };
        Ok(Some((id.parse()?, lease.parse()?, scope, retired)))
    }

    async fn revision(
        &self,
        scope: &InstanceScope,
        id: Uuid,
        lease: Uuid,
    ) -> Result<Instance> {
        let mut tx = scoped_transaction(&self.0, scope).await?;
        let Json(instance): Json<Instance> = sqlx::query_scalar(
            "SELECT r.payload FROM gol_instance_archives a
             JOIN gol_instance_archive_schedule s USING (tenant_id, archive_id)
             JOIN gol_instance_revisions r
                 USING (tenant_id, owner_id, workspace_id, capability_id,
                        installation_id, instance_id, revision)
             WHERE a.archive_id=$1::text::uuid AND s.lease=$2::text::uuid
               AND s.due_at > statement_timestamp() AND NOT a.retired AND a.pin IS NULL",
        )
        .bind(id.to_string())
        .bind(lease.to_string())
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(instance)
    }
}

#[async_trait::async_trait]
impl ArchiveQueue for PgArchiveQueue {
    async fn tenants(&self) -> Result<Vec<String>> {
        self.0.archive_tenants().await
    }

    async fn claim(&self, tenant: &str) -> Result<Option<Claim>> {
        let Some((object, lease, scope, retired)) =
            self.reserve(tenant).await?
        else {
            return Ok(None);
        };
        let work = if retired {
            ArchiveWork::Remove
        } else {
            ArchiveWork::Publish(Box::new(
                self.revision(&scope, object, lease).await?,
            ))
        };
        Ok(Some(Claim {
            scope,
            object,
            lease,
            work,
        }))
    }

    async fn finish(&self, claim: &Claim, outcome: Outcome) -> Result<()> {
        let mut tx = scoped_transaction(&self.0, &claim.scope).await?;
        let id = claim.object.to_string();
        // Lock in the same order as the retirement trigger. A late worker
        // cannot activate its pin after the lease has changed or expired.
        let retired: bool = sqlx::query_scalar(
            "SELECT retired FROM gol_instance_archives
             WHERE archive_id=$1::text::uuid AND pin IS NULL FOR UPDATE",
        )
        .bind(&id)
        .fetch_one(&mut *tx)
        .await?;
        let released = sqlx::query(
            "DELETE FROM gol_instance_archive_schedule
             WHERE tenant_id=$1 AND archive_id=$2::text::uuid
               AND lease=$3::text::uuid AND due_at > statement_timestamp()",
        )
        .bind(&claim.scope.tenant_id)
        .bind(&id)
        .bind(claim.lease.to_string())
        .execute(&mut *tx)
        .await?;
        ensure!(released.rows_affected() == 1, "Expired archive lease");
        let applied = match outcome {
            Outcome::Verified(pin) => {
                ensure!(!retired, "Retired archive");
                sqlx::query(
                    "UPDATE gol_instance_archives SET pin=$2 WHERE archive_id=$1::text::uuid",
                )
                .bind(&id)
                .bind(pin.0.as_slice())
                .execute(&mut *tx)
                .await?
            },
            Outcome::Removed => {
                ensure!(retired, "Active archive");
                sqlx::query("DELETE FROM gol_instance_archives WHERE archive_id=$1::text::uuid")
                    .bind(&id)
                    .execute(&mut *tx)
                    .await?
            },
        };
        ensure!(applied.rows_affected() == 1, "Archive claim unavailable");
        tx.commit().await?;
        Ok(())
    }
}
