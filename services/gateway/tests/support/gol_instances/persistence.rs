use anyhow::{Context, Result, ensure};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::{Conflict, Database, InstanceStore, PgInstanceStore};
use super::concurrency::{assert_concurrency, assert_pool_headroom};
use super::fixture::{ExpectedPrevious, Guard, create, sample_scope};
use super::isolation::assert_isolation;
use super::migration::assert_atomic_cycle;
use super::references::assert_links;
use super::resilience::assert_recovery;

#[tokio::test]
async fn transactions_isolate_revisions_and_recheck_authority() -> Result<()> {
    let container = Postgres::default()
        .with_fsync_enabled()
        .with_init_sql(concat!(
            "CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; ",
            "GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;\n",
            include_str!("../../../../../platform/eskg/postgres/schema.sql"),
        ).as_bytes().to_vec())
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
    request.document_import =
        Some(crate::application::ports::instances::ImportReceipt {
            installation_id: super::fixture::id(),
            selection: crate::application::ports::instances::DocumentImport {
                capability_id: "collection.input.records".into(),
                version: "1".into(),
                revision: super::fixture::id(),
                instance_id: super::fixture::id(),
                expected_revision: 1,
                definition: original.definition.clone(),
            },
        });
    let altered = store
        .commit(&scope, &request, &Guard(true))
        .await
        .err()
        .context("Changed provenance accepted")?;
    ensure!(altered.is::<Conflict>());
    request.document_import = None;
    request.instance.body.fields.clear();
    let conflict = store
        .commit(&scope, &request, &Guard(true))
        .await
        .err()
        .context("replay accepted")?;
    ensure!(conflict.is::<Conflict>());
    assert_recovery(database.clone(), &scope, &original).await?;
    assert_isolation(&store, &scope, &original).await?;
    super::isolation::assert_writer_replay(&store, &scope).await?;
    assert_links(&store, &scope, &original).await?;
    assert_concurrency(&store, &scope, &original).await?;
    super::imports::assert_source_pin(&store).await?;
    assert_atomic_cycle(&store).await?;
    assert_pool_headroom(&store).await?;
    super::knowledge::assert_publication(&store)
        .await
        .context("Gateway journal publication")?;
    Ok(())
}
