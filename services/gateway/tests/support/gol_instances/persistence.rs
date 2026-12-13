use anyhow::{Context, Result, ensure};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::{Conflict, Database, InstanceStore, PgInstanceStore};
use super::concurrency::{assert_concurrency, assert_pool_headroom};
use super::fixture::{ExpectedPrevious, Guard, create, sample_scope};
use super::isolation::assert_isolation;
use super::references::assert_links;
use super::resilience::assert_recovery;

#[tokio::test]
async fn transactions_isolate_revisions_and_recheck_authority() -> Result<()> {
    let container = Postgres::default()
        .with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec())
        .with_tag("18.6-alpine")
        .start()
        .await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?,
    ))
    .await?;
    database.verify_security().await?;
    let store = PgInstanceStore::new(database.clone());
    let scope = sample_scope();
    let mut request = create(&scope);
    ensure!(store.commit(&scope, &request, &Guard(false)).await.is_err());
    ensure!(
        store
            .get(&scope, &request.instance.instance_id)
            .await?
            .is_none()
    );
    let original = store.commit(&scope, &request, &Guard(true)).await?;
    ensure!(
        store
            .commit(&scope, &request, &ExpectedPrevious(&original))
            .await? ==
            original
    );
    ensure!(store.commit(&scope, &request, &Guard(false)).await.is_err());
    request.instance.body.fields.clear();
    let conflict = store
        .commit(&scope, &request, &Guard(true))
        .await
        .err()
        .context("replay accepted")?;
    ensure!(conflict.is::<Conflict>());
    assert_recovery(database.clone(), &scope, &original).await?;
    assert_isolation(&store, &scope, &original).await?;
    assert_links(&store, &scope, &original).await?;
    assert_concurrency(&store, &scope, &original).await?;
    assert_pool_headroom(&store).await?;
    Ok(())
}
