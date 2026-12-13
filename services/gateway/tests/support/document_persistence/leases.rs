use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::*;
use crate::adapters::outbound::database::pengolo::PgPengoloStore;
use crate::application::ports::pengolo_store::{Collection, PengoloStore};
use crate::application::usecases::embedding::tests::fixture_profile;
use crate::domain::pengolo::Record;

#[tokio::test]
async fn claims_skip_locked_jobs_and_expired_failures_preserve_retry()
-> Result<()> {
    use std::time::Duration;

    let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
    let database = Database::connect_with_limit(
        &format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?,
        ),
        3,
    )
    .await?;
    database.verify_security().await?;
    let files = PgPengoloStore::new(database.clone());
    let index = PgDocumentIndex::new(database);
    let first = Record {
        id: "a".repeat(32),
        owner_id: "alice".into(),
        project_id: None,
        expires_at: Some(now() + 120_000),
        revision: 1,
        updated_at: 0,
        data: json!({"status":"ready","checksum":"fixture"}),
    };
    let second = Record {
        id: "b".repeat(32),
        ..first.clone()
    };
    for (tenant, file) in [
        ("tenant_a", &first),
        ("tenant_a", &second),
        ("tenant_b", &first),
    ] {
        files
            .save(tenant, Collection::File, file, false, None)
            .await?;
        index.enqueue(tenant, &file.id).await?;
    }

    let mut locked = index.database.tenant("tenant_a").await?;
    sqlx::query("SELECT source_id FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2 FOR UPDATE")
        .bind("tenant_a").bind(&first.id).fetch_one(&mut *locked).await?;
    let (skipped, independent) =
        tokio::time::timeout(Duration::from_secs(3), async {
            tokio::try_join!(index.claim("tenant_a"), index.claim("tenant_b"))
        })
        .await
        .context("Claims waited on an unrelated locked job")??;
    let skipped = skipped.context("Missing unlocked tenant job")?;
    assert_eq!(skipped.source_id, second.id);
    let independent = independent.context("Missing independent tenant job")?;
    assert_eq!(independent.source_id, first.id);
    locked.rollback().await?;

    let profile = fixture_profile(2, "r1")?;
    let unit = Unit {
        id: "d".repeat(64),
        ordinal: 0,
        text: "preuve".into(),
        start: 0,
        end: 6,
        page: None,
        facts: Vec::new(),
    };
    let feature = Feature {
        unit_id: unit.id.clone(),
        ordinal: -1,
        embedding: vec![0.1, -0.75],
    };
    index
        .stage(
            "tenant_a",
            &skipped,
            std::slice::from_ref(&unit),
            std::slice::from_ref(&feature),
            Some(&profile),
        )
        .await?;
    let mut transaction = index.database.tenant("tenant_a").await?;
    let stored: (String, Option<i32>, Vec<f32>) = sqlx::query_as(
        "SELECT u.text,(u.location->>'page')::integer,f.embedding
         FROM retrieval_units u JOIN retrieval_features f
           ON f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision
         WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3",
    )
    .bind("tenant_a").bind(&second.id).bind(&skipped.revision)
    .fetch_one(&mut *transaction).await?;
    transaction.commit().await?;
    assert_eq!(stored, (unit.text, None, feature.embedding));

    let expired = index
        .claim("tenant_a")
        .await?
        .context("Missing released job")?;
    assert_eq!(expired.source_id, first.id);
    let mut transaction = index.database.tenant("tenant_a").await?;
    sqlx::query("UPDATE retrieval_jobs SET lease_expires=0,attempts=8 WHERE tenant_id=$1 AND source_id=$2")
        .bind("tenant_a").bind(&first.id).execute(&mut *transaction).await?;
    transaction.commit().await?;
    index.fail("tenant_a", &expired, "unavailable").await?;

    let mut transaction = index.database.tenant("tenant_a").await?;
    let queue: (Option<String>, i64) = sqlx::query_as(
        "SELECT lease,next_attempt FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
    )
    .bind("tenant_a").bind(&first.id).fetch_one(&mut *transaction).await?;
    transaction.commit().await?;
    assert_eq!(queue, (Some(expired.lease.clone()), 0));
    let file = files
        .get("tenant_a", Collection::File, &first.id, false)
        .await?
        .context("Missing source after lease expiry")?;
    assert!(file.data.get("retrieval").is_none());
    index.renew("tenant_b", &independent).await?;
    index.enqueue("tenant_a", &first.id).await?;
    let retry = index
        .claim("tenant_a")
        .await?
        .context("Missing job after explicit retry")?;
    assert_eq!(retry.source_id, first.id);
    assert_ne!(retry.lease, expired.lease);
    Ok(())
}
