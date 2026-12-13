use anyhow::{Result, ensure};

use super::super::Database;
use super::fixture::{fixture, scope, slot};
use crate::domain::plugin_vault::OwnerCommand;

pub(super) async fn expiry(database: &Database) -> Result<()> {
    let scope = scope();
    let vault = fixture(database, "first", true)?;
    let handle = vault
        .execute(
            &scope,
            Some(&slot()),
            OwnerCommand::Create("fixture".to_owned().into()),
        )
        .await?
        .handle;
    let digest = scope.digest()?;
    let mut tx = database.tenant(scope.tenant).await?;
    sqlx::query("SELECT set_config('app.vault_scope', $1, true)")
        .bind(&digest)
        .execute(&mut *tx)
        .await?;
    sqlx::query(
        "UPDATE plugin_vault_retention SET expires_at=1 WHERE scope_id=$1",
    )
    .bind(&digest)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    ensure!(
        vault
            .execute(&scope, Some(&slot()), OwnerCommand::HumanRead(handle))
            .await
            .is_err()
    );
    vault.cleanup().await?;
    let mut tx = database.tenant(scope.tenant).await?;
    sqlx::query("SELECT set_config('app.vault_scope', $1, true)")
        .bind(&digest)
        .execute(&mut *tx)
        .await?;
    let count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM plugin_vault_entries")
            .fetch_one(&mut *tx)
            .await?;
    ensure!(count == 0);
    tx.commit().await?;
    Ok(())
}
