//! RLS-scoped conditional transitions. Ciphertext is the only value that
//! crosses the storage boundary.

use anyhow::{Context, Result, ensure};
use sqlx::{Postgres, Transaction};
use uuid::Uuid;

use super::connection::Database;
use crate::application::ports::plugin_vault::{
    Address, Change, Commit, Sealed, VaultStore,
};
use crate::domain::plugin_vault::Handle;

pub(crate) struct PgVault(pub Database);

impl PgVault {
    async fn scoped(
        &self,
        address: &Address<'_>,
    ) -> Result<Transaction<'static, Postgres>> {
        let mut tx = self.0.tenant(address.tenant).await?;
        sqlx::query("SELECT set_config('app.vault_scope', $1, true)")
            .bind(address.digest)
            .execute(&mut *tx)
            .await?;
        Ok(tx)
    }
}

#[async_trait::async_trait]
impl VaultStore for PgVault {
    async fn recover(&self, address: &Address<'_>) -> Result<Handle> {
        let mut tx = self.scoped(address).await?;
        let (reference, revision): (String, i64) = sqlx::query_as(
            "INSERT INTO plugin_vault_audit (tenant_id, scope_id, event_id, reference, revision, purpose)
             SELECT tenant_id, scope_id, $3, reference, revision, 'recover'
             FROM plugin_vault_entries JOIN plugin_vault_retention USING (tenant_id, scope_id, reference)
             WHERE tenant_id=$1 AND scope_id=$2 AND expires_at > extract(epoch FROM clock_timestamp())
             RETURNING reference, revision"
        ).bind(address.tenant).bind(address.digest).bind(Uuid::new_v4().to_string())
            .fetch_one(&mut *tx).await?;
        let handle = Handle::parse(&reference, revision)?;
        tx.commit().await?;
        Ok(handle)
    }

    async fn read(
        &self,
        address: &Address<'_>,
        handle: Handle,
    ) -> Result<Sealed> {
        let mut tx = self.scoped(address).await?;
        let (key_id, envelope, expires_at) = sqlx::query_as(
            "SELECT key_id, envelope, expires_at FROM plugin_vault_entries
             JOIN plugin_vault_retention USING (tenant_id, scope_id, reference)
             WHERE tenant_id=$1 AND scope_id=$2 AND reference=$3 AND revision=$4
             AND envelope IS NOT NULL AND expires_at > extract(epoch FROM clock_timestamp())")
            .bind(address.tenant).bind(address.digest).bind(handle.reference.to_string())
            .bind(handle.revision).fetch_one(&mut *tx).await?;
        tx.commit().await?;
        Ok(Sealed {
            key_id,
            envelope,
            expires_at,
        })
    }

    async fn commit(
        &self,
        address: &Address<'_>,
        effect: Commit,
    ) -> Result<()> {
        let mut tx = self.scoped(address).await?;
        let handle = effect.handle;
        let reference = handle.reference.to_string();
        let purpose = serde_json::to_value(effect.purpose)?;
        let event_id = match &effect.change {
            Change::UseCredential(id) => *id,
            _ => Uuid::new_v4(),
        };
        match effect.change {
            Change::Insert(entry) => {
                sqlx::query(
                    "INSERT INTO plugin_vault_retention (tenant_id, scope_id, reference, expires_at)
                     VALUES ($1,$2,$3,$4)")
                    .bind(address.tenant).bind(address.digest).bind(&reference)
                    .bind(entry.expires_at).execute(&mut *tx).await?;
                sqlx::query(
                    "INSERT INTO plugin_vault_entries (tenant_id, scope_id, reference, revision, key_id, envelope)
                     VALUES ($1,$2,$3,1,$4,$5)")
                    .bind(address.tenant).bind(address.digest).bind(&reference)
                    .bind(entry.key_id).bind(entry.envelope).execute(&mut *tx).await?;
            },
            change => apply_existing(&mut tx, address, handle, change).await?,
        }
        sqlx::query(
            "INSERT INTO plugin_vault_audit (tenant_id, scope_id, event_id, reference, revision, purpose)
             VALUES ($1,$2,$3,$4,$5,$6)")
            .bind(address.tenant).bind(address.digest).bind(event_id.to_string())
            .bind(reference).bind(handle.revision).bind(purpose.as_str().context("Unknown vault operation")?)
            .execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(())
    }

    async fn cleanup(&self) -> Result<()> {
        self.0.expire_vault_entries().await
    }
}

async fn apply_existing(
    tx: &mut Transaction<'_, Postgres>,
    address: &Address<'_>,
    handle: Handle,
    change: Change,
) -> Result<()> {
    let reference = handle.reference.to_string();
    let expected =
        if matches!(change, Change::Disclose | Change::UseCredential(_)) {
            handle.revision
        } else {
            handle
                .revision
                .checked_sub(1)
                .context("Missing predecessor")?
        };
    // Lock retention first to agree with cascading maintenance deletes.
    let expiry: i64 = sqlx::query_scalar(
        "SELECT expires_at FROM plugin_vault_retention
         WHERE tenant_id=$1 AND scope_id=$2 AND reference=$3
         FOR UPDATE",
    )
    .bind(address.tenant)
    .bind(address.digest)
    .bind(&reference)
    .fetch_one(&mut **tx)
    .await?;
    let live: bool = sqlx::query_scalar(
        "SELECT envelope IS NOT NULL AND $5::bigint > extract(epoch FROM clock_timestamp())
         FROM plugin_vault_entries
         WHERE tenant_id=$1 AND scope_id=$2 AND reference=$3 AND revision=$4 FOR UPDATE")
        .bind(address.tenant).bind(address.digest).bind(&reference).bind(expected).bind(expiry)
        .fetch_one(&mut **tx).await?;
    ensure!(
        live || matches!(change, Change::Delete),
        "Inactive vault entry"
    );
    match change {
        Change::Delete => {
            sqlx::query(
                "DELETE FROM plugin_vault_retention WHERE tenant_id=$1 AND scope_id=$2 AND reference=$3")
                .bind(address.tenant).bind(address.digest).bind(reference)
                .execute(&mut **tx).await?;
        },
        Change::Replace(_) | Change::Revoke => {
            let (id, envelope) = if let Change::Replace(entry) = change {
                ensure!(entry.expires_at == expiry, "Retention changed");
                (Some(entry.key_id), Some(entry.envelope))
            } else {
                (None, None)
            };
            sqlx::query(
                "UPDATE plugin_vault_entries SET revision=$4,key_id=$5,envelope=$6
                 WHERE tenant_id=$1 AND scope_id=$2 AND reference=$3")
                .bind(address.tenant).bind(address.digest).bind(reference)
                .bind(handle.revision).bind(id).bind(envelope).execute(&mut **tx).await?;
        },
        Change::Disclose | Change::UseCredential(_) => {},
        Change::Insert(_) => anyhow::bail!("Cannot replace by insertion"),
    }
    Ok(())
}

#[cfg(test)]
#[path = "../../../../tests/support/plugin_vault/mod.rs"]
mod tests;
