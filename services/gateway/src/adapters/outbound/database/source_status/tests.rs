//! Exercise the real SQLx migrations with an application role and pool reuse.

use anyhow::{Context, Result};
use galadril_registry::domain::acquisition::{
    Source, SourceSpec, SourceState,
};
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::runners::AsyncRunner as _;
use testcontainers_modules::testcontainers::{ContainerAsync, ImageExt as _};

use super::PgSourceStatus;
use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::source_status::SourceStatusStore;

const MINIMUM: u32 = 120;
const TENANT: &str = "tenant_a";
const OTHER: &str = "tenant_b";
const ROLE: &str = "
    CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS
        PASSWORD 'galadril_app';
    GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;
    CREATE EXTENSION pg_trgm;";

fn source(version: u64, state: SourceState) -> Source {
    Source {
        id: "weather".into(),
        owner: "alice".into(),
        version,
        state,
        spec: SourceSpec {
            connector: "http".into(),
            catalog_version: "v1".into(),
            connection: "weather".into(),
            selection: "daily".into(),
            interval_seconds: 300,
            group: "weather".into(),
            pipeline_id: "weather".into(),
            revision_id: "a".repeat(40),
            source_id: "weather".into(),
            ontology_id: "weather".into(),
            symbol_key: "weather::Observation".into(),
            file_name: "weather.json".into(),
            media_type: "application/json".into(),
            classification: "public".into(),
            purpose: "forecast".into(),
            retention_days: 1,
        },
    }
}

async fn database() -> Result<(ContainerAsync<Postgres>, String)> {
    let postgres = Postgres::default()
        .with_init_sql(ROLE.as_bytes().to_vec())
        .with_tag("18.6-alpine")
        .start()
        .await?;
    let url = format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        postgres.get_host().await?,
        postgres.get_host_port_ipv4(5432).await?
    );
    Ok((postgres, url))
}

#[tokio::test]
async fn source_status_survives_restart_and_serializes_replicas() -> Result<()>
{
    let (_postgres, url) = database().await?;
    let active = source(3, SourceState::Active);
    active.spec.validate()?;
    let first = PgSourceStatus(Database::connect_with_limit(&url, 2).await?);
    first.0.verify_security().await?;
    let (a, b) = tokio::try_join!(
        first.claim(TENANT, &active, "worker", "a", MINIMUM),
        first.claim(TENANT, &active, "worker", "b", MINIMUM),
    )?;
    assert_ne!(a.is_some(), b.is_some());
    let replica = if a.is_some() { "a" } else { "b" };
    let lease = a.or(b).context("No winning replica")?;
    assert!(!lease.probe);
    drop(first);

    let db = Database::connect_with_limit(&url, 1).await?;
    let store = PgSourceStatus(db);
    assert_eq!(store.status(TENANT, &active).await?, "running");
    assert!(
        store
            .claim(TENANT, &active, "worker", "c", MINIMUM)
            .await?
            .is_none()
    );
    let token = lease.token.as_str();
    for (tenant, worker, name, key) in [
        (OTHER, "worker", replica, token),
        (TENANT, "other", replica, token),
        (TENANT, "worker", "c", token),
        (TENANT, "worker", replica, "wrong"),
    ] {
        let attempt = store.check(tenant, &active, worker, name, key).await;
        assert!(attempt.is_err());
    }
    let check = || store.check(TENANT, &active, "worker", replica, token);
    let finish =
        || store.finish(TENANT, &active, "worker", replica, token, "success");
    assert!(finish().await.is_err());
    let (left, right) = tokio::join!(check(), check());
    assert_ne!(left.is_ok(), right.is_ok());
    finish().await?;
    assert!(finish().await.is_err());
    assert_eq!(store.status(TENANT, &active).await?, "ready");
    assert!(
        store
            .claim(TENANT, &active, "worker", "c", MINIMUM)
            .await?
            .is_none()
    );

    verify_tenant_boundaries(&store, &active).await?;
    verify_expiry_and_fencing(&store, &active).await?;
    verify_probes(&store).await?;
    verify_absent(&store).await
}

async fn verify_absent(store: &PgSourceStatus) -> Result<()> {
    let active = source(7, SourceState::Active);
    replenish(store, TENANT).await?;
    let lease = store
        .claim(TENANT, &active, "worker", "b", MINIMUM)
        .await?
        .context("Reactivation failed")?;
    store
        .check(TENANT, &active, "worker", "b", &lease.token)
        .await?;
    store
        .finish(TENANT, &active, "worker", "b", &lease.token, "absent")
        .await?;
    assert_eq!(store.status(TENANT, &active).await?, "ready");
    Ok(())
}

async fn verify_tenant_boundaries(
    store: &PgSourceStatus,
    active: &Source,
) -> Result<()> {
    assert_eq!(store.status(OTHER, active).await?, "idle");
    store
        .claim(OTHER, active, "worker", "c", MINIMUM)
        .await?
        .context("Tenant blocked")?;
    for tenant in [TENANT, OTHER] {
        let mut tx = store.0.tenant(tenant).await?;
        let visible: Vec<String> =
            sqlx::query_scalar("SELECT tenant_id FROM acquisition_leases")
                .fetch_all(&mut *tx)
                .await?;
        assert_eq!(visible, [tenant]);
        let budgets: Vec<String> =
            sqlx::query_scalar("SELECT tenant_id FROM acquisition_budgets")
                .fetch_all(&mut *tx)
                .await?;
        assert_eq!(budgets, [tenant]);
        sqlx::query("UPDATE acquisition_budgets SET due_at='infinity'")
            .execute(&mut *tx)
            .await?;
        sqlx::query("UPDATE acquisition_leases SET generation=99")
            .execute(&mut *tx)
            .await?;
        tx.rollback().await?;
    }
    assert_eq!(store.status(TENANT, active).await?, "ready");
    assert_eq!(store.status(OTHER, active).await?, "running");
    let hidden: i64 =
        sqlx::query_scalar("SELECT count(*) FROM acquisition_leases")
            .fetch_one(store.0.system())
            .await?;
    assert_eq!(hidden, 0);
    let hidden_budgets: i64 =
        sqlx::query_scalar("SELECT count(*) FROM acquisition_budgets")
            .fetch_one(store.0.system())
            .await?;
    assert_eq!(hidden_budgets, 0);
    let forged = "INSERT INTO acquisition_budgets
                      (tenant_id, connection_id, selection_id)
                  VALUES ('tenant_b','forged','forged')";
    assert!(sqlx::query(forged).execute(store.0.system()).await.is_err());
    let mut tx = store.0.tenant(TENANT).await?;
    assert!(sqlx::query(forged).execute(&mut *tx).await.is_err());
    tx.rollback().await?;
    let insert = "INSERT INTO acquisition_leases
                    (tenant_id, source_id, generation)
                  VALUES ('tenant_b','forged',1)";
    assert!(sqlx::query(insert).execute(store.0.system()).await.is_err());
    let mut tx = store.0.tenant(TENANT).await?;
    assert!(sqlx::query(insert).execute(&mut *tx).await.is_err());
    tx.rollback().await?;
    Ok(())
}

async fn expire(store: &PgSourceStatus, due: bool) -> Result<()> {
    let mut tx = store.0.tenant(OTHER).await?;
    sqlx::query(
        "UPDATE acquisition_leases SET expires_at=clock_timestamp(),
            due_at=CASE WHEN $1 THEN clock_timestamp() ELSE due_at END
         WHERE source_id='weather'",
    )
    .bind(due)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    if due {
        replenish(store, OTHER).await?;
    }
    Ok(())
}

async fn verify_expiry_and_fencing(
    store: &PgSourceStatus,
    active: &Source,
) -> Result<()> {
    expire(store, false).await?;
    assert_eq!(store.status(OTHER, active).await?, "error");
    let claim = || store.claim(OTHER, active, "worker", "b", MINIMUM);
    assert!(claim().await?.is_none());
    expire(store, true).await?;
    let old = claim().await?.context("Lost failover")?;
    store
        .check(OTHER, active, "worker", "b", &old.token)
        .await?;
    expire(store, true).await?;
    let late = store
        .finish(OTHER, active, "worker", "b", &old.token, "success")
        .await;
    assert!(late.is_err());
    let next = claim().await?.context("Lost reservation recovery")?;
    let check = |key| store.check(OTHER, active, "worker", "b", key);
    assert!(check(&old.token).await.is_err());
    let revoked = source(4, SourceState::Revoked);
    assert_eq!(store.status(OTHER, &revoked).await?, "idle");
    assert!(check(&next.token).await.is_err());
    assert!(claim().await?.is_none());
    assert_eq!(store.status(OTHER, active).await?, "unavailable");
    Ok(())
}

async fn verify_probes(store: &PgSourceStatus) -> Result<()> {
    for state in [
        SourceState::Draft,
        SourceState::Active,
        SourceState::Revoked,
        SourceState::Deleted,
    ] {
        assert!(
            store
                .probe(TENANT, &source(4, state), MINIMUM)
                .await
                .is_err()
        );
    }
    let suspended = source(5, SourceState::Suspended);
    let claim = || store.claim(TENANT, &suspended, "worker", "b", MINIMUM);
    assert!(claim().await?.is_none());
    assert!(store.probe(TENANT, &suspended, MINIMUM).await.is_err());
    replenish(store, TENANT).await?;
    store.probe(TENANT, &suspended, MINIMUM).await?;
    assert_eq!(store.status(TENANT, &suspended).await?, "testing");
    let lease = claim().await?.context("Queued probe lost")?;
    assert!(lease.probe);
    assert!(store.probe(TENANT, &suspended, MINIMUM).await.is_err());
    assert!(claim().await?.is_none());
    let checked = store
        .check(TENANT, &suspended, "worker", "b", &lease.token)
        .await?;
    assert!(checked.probe);
    store
        .finish(TENANT, &suspended, "worker", "b", &lease.token, "retry")
        .await?;
    assert_eq!(store.status(TENANT, &suspended).await?, "error");
    assert!(claim().await?.is_none());
    verify_lost_probe(store).await
}

async fn verify_lost_probe(store: &PgSourceStatus) -> Result<()> {
    let validated = source(6, SourceState::Validated);
    let claim = || store.claim(OTHER, &validated, "worker", "b", MINIMUM);
    replenish(store, OTHER).await?;
    store.probe(OTHER, &validated, MINIMUM).await?;
    let lease = claim().await?.context("Validated probe missing")?;
    expire(store, false).await?;
    let late = store
        .check(OTHER, &validated, "worker", "b", &lease.token)
        .await;
    assert!(late.is_err());
    assert!(claim().await?.is_none());
    assert_eq!(store.status(OTHER, &validated).await?, "error");
    assert!(store.probe(OTHER, &validated, MINIMUM).await.is_err());
    expire(store, true).await?;
    store.probe(OTHER, &validated, MINIMUM).await?;
    assert!(claim().await?.is_some());
    Ok(())
}

#[tokio::test]
async fn source_status_bounds_worker_replay_across_replicas() -> Result<()> {
    let (_postgres, url) = database().await?;
    let first = PgSourceStatus(Database::connect_with_limit(&url, 2).await?);
    first.0.verify_security().await?;
    let nonce = "f9".repeat(32);
    let reserve = || first.reserve_nonce(TENANT, "worker", &nonce);
    let (a, b) = tokio::join!(reserve(), reserve());
    assert_ne!(a.is_ok(), b.is_ok());
    verify_budget(&first).await?;
    drop(first);

    let store = PgSourceStatus(Database::connect_with_limit(&url, 1).await?);
    let replay = store.reserve_nonce(TENANT, "worker", &nonce).await;
    assert!(replay.is_err());
    store.reserve_nonce(OTHER, "worker", &nonce).await?;
    store.reserve_nonce(TENANT, "second", &nonce).await?;
    for bad in ["".into(), "x".repeat(64), "A".repeat(64), "f".repeat(65)] {
        assert!(store.reserve_nonce(TENANT, "worker", &bad).await.is_err());
    }
    let hidden: i64 =
        sqlx::query_scalar("SELECT count(*) FROM acquisition_nonces")
            .fetch_one(store.0.system())
            .await?;
    assert_eq!(hidden, 0);
    for tenant in [TENANT, OTHER] {
        let mut tx = store.0.tenant(tenant).await?;
        let visible: Vec<String> = sqlx::query_scalar(
            "SELECT DISTINCT tenant_id FROM acquisition_nonces",
        )
        .fetch_all(&mut *tx)
        .await?;
        assert_eq!(visible, [tenant]);
        sqlx::query("DELETE FROM acquisition_nonces")
            .execute(&mut *tx)
            .await?;
        tx.rollback().await?;
        assert!(store.reserve_nonce(tenant, "worker", &nonce).await.is_err());
    }
    let forged = "INSERT INTO acquisition_nonces
                     (tenant_id, worker_id, digest, expires_at)
                  VALUES ('tenant_b','forged',sha256('forged'),now())";
    assert!(sqlx::query(forged).execute(store.0.system()).await.is_err());
    let mut tx = store.0.tenant(TENANT).await?;
    assert!(sqlx::query(forged).execute(&mut *tx).await.is_err());
    tx.rollback().await?;
    Ok(())
}

async fn verify_budget(store: &PgSourceStatus) -> Result<()> {
    let mut tx = store.0.tenant(TENANT).await?;
    sqlx::query(
        "INSERT INTO acquisition_nonces (tenant_id, worker_id, digest, expires_at)
         SELECT $1, 'busy', sha256(convert_to(i::text, 'UTF8')),
                clock_timestamp() + CASE WHEN i = 1 THEN INTERVAL '-1 second'
                                         ELSE INTERVAL '90 seconds' END
         FROM generate_series(1,4096) AS i",
    )
    .bind(TENANT)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let left = "a".repeat(64);
    let right = "b".repeat(64);
    let (a, b) = tokio::join!(
        store.reserve_nonce(TENANT, "busy", &left),
        store.reserve_nonce(TENANT, "busy", &right),
    );
    assert_ne!(a.is_ok(), b.is_ok());
    let mut tx = store.0.tenant(TENANT).await?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM acquisition_nonces WHERE worker_id='busy'",
    )
    .fetch_one(&mut *tx)
    .await?;
    assert_eq!(total, 4096);
    tx.commit().await?;
    Ok(())
}

#[tokio::test]
async fn source_status_budget_stops_aliases_and_reactivation() -> Result<()> {
    let (_postgres, url) = database().await?;
    let store = PgSourceStatus(Database::connect_with_limit(&url, 2).await?);
    let active = source(3, SourceState::Active);
    let mut alias = active.clone();
    alias.id = "alias".into();
    let mut probe = source(2, SourceState::Validated);
    probe.id = "test".into();
    store.probe(TENANT, &probe, MINIMUM).await?;

    let (a, b) = tokio::try_join!(
        store.claim(TENANT, &active, "worker", "a", MINIMUM),
        store.claim(TENANT, &alias, "worker", "b", MINIMUM),
    )?;
    assert_ne!(a.is_some(), b.is_some());
    let test = store.claim(TENANT, &probe, "worker", "b", MINIMUM);
    assert!(test.await?.is_none());
    let mut suspended = source(4, SourceState::Suspended);
    if b.is_some() {
        suspended.id.clone_from(&alias.id);
    }
    assert!(store.probe(TENANT, &suspended, MINIMUM).await.is_err());
    let mut resumed = source(5, SourceState::Active);
    resumed.id.clone_from(&suspended.id);
    let early = store.claim(TENANT, &resumed, "worker", "c", MINIMUM);
    assert!(early.await?.is_none());
    let unchanged = store.claim(TENANT, &resumed, "worker", "c", 1);
    assert!(unchanged.await?.is_none());
    replenish(&store, TENANT).await?;
    let allowed = store.claim(TENANT, &resumed, "worker", "c", MINIMUM);
    assert!(allowed.await?.is_some());
    alias.spec.selection = "other".into();
    alias.version = 6;
    let independent = store.claim(TENANT, &alias, "worker", "c", MINIMUM);
    assert!(independent.await?.is_some());
    Ok(())
}

#[tokio::test]
async fn source_status_budget_blocks_repeated_successful_probe() -> Result<()>
{
    let (_postgres, url) = database().await?;
    let store = PgSourceStatus(Database::connect(&url).await?);
    let source = source(2, SourceState::Validated);
    store.probe(TENANT, &source, MINIMUM).await?;
    let lease = store
        .claim(TENANT, &source, "worker", "b", MINIMUM)
        .await?
        .context("Missing first probe")?;
    store
        .check(TENANT, &source, "worker", "b", &lease.token)
        .await?;
    store
        .finish(TENANT, &source, "worker", "b", &lease.token, "success")
        .await?;
    assert!(store.probe(TENANT, &source, MINIMUM).await.is_err());
    Ok(())
}

#[tokio::test]
async fn source_status_expires_an_offline_probe() -> Result<()> {
    let (_postgres, url) = database().await?;
    let store = PgSourceStatus(Database::connect(&url).await?);
    let probe = source(2, SourceState::Validated);
    store.probe(TENANT, &probe, MINIMUM).await?;
    assert_eq!(store.status(TENANT, &probe).await?, "testing");
    let mut tx = store.0.tenant(TENANT).await?;
    sqlx::query(
        "UPDATE acquisition_leases SET queued_until=clock_timestamp()",
    )
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    assert_eq!(store.status(TENANT, &probe).await?, "error");
    let claim = || store.claim(TENANT, &probe, "worker", "b", MINIMUM);
    assert!(claim().await?.is_none());
    store.probe(TENANT, &probe, MINIMUM).await?;
    assert!(claim().await?.is_some());
    Ok(())
}

async fn replenish(store: &PgSourceStatus, tenant: &str) -> Result<()> {
    let mut tx = store.0.tenant(tenant).await?;
    sqlx::query(
        "UPDATE acquisition_budgets
         SET claimed_at = clock_timestamp() - INTERVAL '1 hour',
             due_at = clock_timestamp() - INTERVAL '1 minute'",
    )
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(())
}

#[tokio::test]
async fn multitenant_rejected_receipts_preserve_generation_watermarks()
-> Result<()> {
    let (_postgres, url) = database().await?;
    let store = PgSourceStatus(Database::connect(&url).await?);
    let active = source(3, SourceState::Active);
    let revoked = source(4, SourceState::Revoked);
    let next = source(5, SourceState::Active);
    let a = store
        .claim(TENANT, &active, "worker", "a", MINIMUM)
        .await?
        .context("Missing first tenant lease")?;
    let b = store
        .claim(OTHER, &active, "worker", "a", MINIMUM)
        .await?
        .context("Missing second tenant lease")?;
    store.check(OTHER, &active, "worker", "a", &b.token).await?;

    let rejected =
        store.check(TENANT, &revoked, "worker", "a", &a.token).await;
    assert!(rejected.is_err());
    let rejected = store
        .finish(OTHER, &next, "worker", "a", &b.token, "success")
        .await;
    assert!(rejected.is_err());
    drop(store);

    let restarted = PgSourceStatus(Database::connect(&url).await?);
    for tenant in [TENANT, OTHER] {
        assert_eq!(restarted.status(tenant, &active).await?, "unavailable");
    }
    let old = restarted
        .check(TENANT, &active, "worker", "a", &a.token)
        .await;
    assert!(old.is_err());
    let old = restarted
        .finish(OTHER, &active, "worker", "a", &b.token, "success")
        .await;
    assert!(old.is_err());
    Ok(())
}

#[tokio::test]
async fn multitenant_revocation_fences_a_waiting_finalizer() -> Result<()> {
    use std::time::Duration;

    let (_postgres, url) = database().await?;
    let store = PgSourceStatus(Database::connect_with_limit(&url, 3).await?);
    let active = source(3, SourceState::Active);
    let revoked = source(4, SourceState::Revoked);
    let lease = store
        .claim(TENANT, &active, "worker", "a", MINIMUM)
        .await?
        .context("Missing active lease")?;
    store
        .check(TENANT, &active, "worker", "a", &lease.token)
        .await?;

    let mut tx = store.observe(TENANT, &revoked).await?;
    let revoke = async {
        // Wait for the competing transaction to reach the actual database
        // lock. A fixed delay could pass without exercising the race.
        tokio::time::timeout(Duration::from_secs(10), async {
            loop {
                sqlx::query("SELECT pg_stat_clear_snapshot()")
                    .execute(&mut *tx)
                    .await?;
                let waiting: bool = sqlx::query_scalar(
                    "SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                     WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid)))",
                )
                .fetch_one(&mut *tx)
                .await?;
                if waiting {
                    return Ok::<(), sqlx::Error>(());
                }
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
        })
        .await??;
        let independent = tokio::time::timeout(
            Duration::from_secs(10),
            store.claim(OTHER, &active, "worker", "a", MINIMUM),
        )
        .await??
        .context("An unrelated tenant lost its lease")?;
        tx.commit().await?;
        Ok::<_, anyhow::Error>(independent)
    };
    let complete =
        store.finish(TENANT, &active, "worker", "a", &lease.token, "success");
    let (other, stale) = tokio::join!(revoke, complete);
    let other = other?;
    assert!(stale.is_err());
    assert_eq!(store.status(TENANT, &active).await?, "unavailable");
    assert_eq!(store.status(TENANT, &revoked).await?, "idle");
    store
        .check(OTHER, &active, "worker", "a", &other.token)
        .await?;
    store
        .finish(OTHER, &active, "worker", "a", &other.token, "success")
        .await?;
    assert_eq!(store.status(OTHER, &active).await?, "ready");
    Ok(())
}
