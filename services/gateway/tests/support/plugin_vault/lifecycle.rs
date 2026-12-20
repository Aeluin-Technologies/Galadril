use anyhow::{Result, ensure};
use secrecy::ExposeSecret as _;
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::Database;
use super::fixture::{fixture, scope, slot};
use super::isolation::check_scope;
use super::pseudonyms::pseudonyms;
use super::retention::expiry;
use crate::application::usecases::vault::Output;
use crate::domain::plugin_vault::OwnerCommand;

#[tokio::test]
async fn vault_postgres_lifecycle() -> Result<()> {
    let container = Postgres::default()
        .with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec())
        .with_tag("18.6-alpine")
        .start().await?;
    let database = Database::connect_with_limit(
        &format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?,
        ),
        2,
    )
    .await?;
    lifecycle(&database).await?;
    super::documents::documents(&database).await?;
    super::credential::credential(&database).await?;
    super::models::models(&database).await?;
    super::models::executions(&database).await?;
    super::model_broker::admission(&database).await?;
    pseudonyms(&database).await?;
    expiry(&database).await
}

async fn lifecycle(database: &Database) -> Result<()> {
    let vault = fixture(database, "first", true)?;
    let scope = scope();
    let slot = slot();
    let create = || OwnerCommand::Create("fixture".to_owned().into());
    let receipt = vault.execute(&scope, Some(&slot), create()).await?;
    ensure!(
        receipt.handle.revision == 1 &&
            matches!(receipt.output, Output::Opaque)
    );
    ensure!(vault.execute(&scope, Some(&slot), create()).await.is_err());
    let recovered = vault
        .execute(&scope, Some(&slot), OwnerCommand::Recover)
        .await?;
    ensure!(
        recovered.handle == receipt.handle &&
            matches!(recovered.output, Output::Opaque)
    );
    check_scope(&vault, &scope, receipt.handle).await?;
    let count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM plugin_vault_entries")
            .fetch_one(database.system())
            .await?;
    ensure!(count == 0);

    let update = || {
        OwnerCommand::Update(receipt.handle, "new fixture".to_owned().into())
    };
    let (a, b) = tokio::join!(
        vault.execute(&scope, Some(&slot), update()),
        vault.execute(&scope, Some(&slot), update())
    );
    ensure!(a.is_ok() != b.is_ok());
    let next = a.or(b)?.handle;
    ensure!(next.revision == 2);
    ensure!(
        vault
            .execute(
                &scope,
                Some(&slot),
                OwnerCommand::HumanRead(receipt.handle)
            )
            .await
            .is_err()
    );
    let rotate = fixture(database, "next", true)?;
    let rotated = rotate
        .execute(&scope, Some(&slot), OwnerCommand::Rotate(next))
        .await?;
    ensure!(
        rotated.handle.revision == 3 &&
            matches!(rotated.output, Output::Opaque)
    );
    let retired = fixture(database, "next", false)?;
    let read = || OwnerCommand::HumanRead(rotated.handle);
    let response = retired.execute(&scope, Some(&slot), read()).await?;
    ensure!(
        matches!(response.output, Output::Human(value) if value.expose_secret() == "new fixture")
    );
    let revoked = retired
        .execute(&scope, None, OwnerCommand::Revoke(rotated.handle))
        .await?;
    ensure!(retired.execute(&scope, Some(&slot), read()).await.is_err());
    ensure!(
        retired
            .execute(&scope, Some(&slot), OwnerCommand::Rotate(revoked.handle))
            .await
            .is_err()
    );
    retired
        .execute(&scope, None, OwnerCommand::Delete(revoked.handle))
        .await?;
    let mut tx = database.tenant(scope.tenant).await?;
    sqlx::query("SELECT set_config('app.vault_scope', $1, true)")
        .bind(scope.digest()?)
        .execute(&mut *tx)
        .await?;
    let counts: (i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM plugin_vault_audit),
                (SELECT count(*) FROM plugin_vault_retention),
                (SELECT count(*) FROM plugin_vault_entries)",
    )
    .fetch_one(&mut *tx)
    .await?;
    ensure!(counts == (7, 0, 0));
    tx.commit().await?;
    Ok(())
}
