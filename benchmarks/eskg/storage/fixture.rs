//! Ephemeral database, RLS subject, counters and private evidence.

use std::{env, fs, path::PathBuf};

use anyhow::{Result, ensure};
use serde_json::Value;
use sqlx::{
    Connection, PgConnection, Postgres, Transaction,
    postgres::PgConnectOptions,
};
use testcontainers_modules::testcontainers::{
    ContainerAsync, GenericImage, ImageExt,
    core::{IntoContainerPort, WaitFor},
    runners::AsyncRunner,
};

const IMAGE: &str = "latest@sha256:b695275e4ae7fa776b2253d5ab58e83e2f306c10983ae06ecff3d452253d73a9";
const READY: &str = "database system is ready to accept connections";

pub(super) async fn start()
-> Result<(ContainerAsync<GenericImage>, PgConnectOptions)> {
    let container = GenericImage::new(
        "ghcr.io/aeluin-technologies/galadril-database",
        IMAGE,
    )
    .with_exposed_port(5432.tcp())
    .with_wait_for(WaitFor::message_on_stderr(READY))
    .with_wait_for(WaitFor::message_on_stderr(READY))
    .with_env_var("POSTGRES_PASSWORD", "postgres")
    .with_env_var("POSTGRES_DB", "galadril_dev")
    .with_env_var("GALADRIL_APP_PASSWORD", "vision_contract")
    .start()
    .await?;
    let host = container.get_host().await?.to_string();
    let port = container.get_host_port_ipv4(5432).await?;
    let status =
        tokio::process::Command::new("benchmarks/eskg/storage/provision")
            .kill_on_drop(true)
            .arg(&host)
            .arg(port.to_string())
            .status()
            .await?;
    ensure!(status.success(), "Vision provisioning failed");
    let options = PgConnectOptions::new()
        .host(&host)
        .port(port)
        .username("galadril_app")
        .password("vision_contract")
        .database("galadril_dev");
    Ok((container, options))
}

pub(super) async fn connect(
    options: &PgConnectOptions,
) -> Result<PgConnection> {
    let mut conn = PgConnection::connect_with(options).await?;
    let admitted: bool = sqlx::query_scalar(
        "SELECT NOT (rolsuper OR rolbypassrls) AND current_user = 'galadril_app'
         FROM pg_roles WHERE rolname = current_user"
    ).fetch_one(&mut conn).await?;
    ensure!(admitted);
    sqlx::raw_sql(
        "SET search_path = public, ag_catalog; SET statement_timeout = '10s'",
    )
    .execute(&mut conn)
    .await?;
    Ok(conn)
}

pub(super) async fn tenant<'a>(
    conn: &'a mut PgConnection,
    tenant_id: &str,
) -> Result<Transaction<'a, Postgres>> {
    let mut tx = conn.begin().await?;
    sqlx::query("SELECT set_config('app.tenant_id', $1, true)")
        .bind(tenant_id)
        .execute(&mut *tx)
        .await?;
    Ok(tx)
}

pub(super) async fn check_isolation(conn: &mut PgConnection) -> Result<()> {
    let protected: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace
         AND relname IN ('eskg_events','entity_states','pipeline_executions','authz_outbox')
         AND relrowsecurity AND relforcerowsecurity"
    ).fetch_one(&mut *conn).await?;
    ensure!(protected == 4);
    let absent: i64 = sqlx::query_scalar("SELECT count(*) FROM eskg_events")
        .fetch_one(&mut *conn)
        .await?;
    ensure!(absent == 0);
    let mut tx = tenant(conn, "scope0").await?;
    let foreign = sqlx::query(
        "INSERT INTO eskg_events (tenant_id,event_id,event_type,event_time)
         VALUES ('scope1','invalid','probe',now())",
    )
    .execute(&mut *tx)
    .await;
    tx.rollback().await?;
    ensure!(
        matches!(foreign, Err(sqlx::Error::Database(e)) if e.code().as_deref() == Some("42501"))
    );
    Ok(())
}

pub(super) async fn metadata(conn: &mut PgConnection) -> Result<Value> {
    Ok(sqlx::query_scalar(
        "SELECT jsonb_build_object('server',current_setting('server_version'),
         'extensions',(SELECT jsonb_object_agg(extname,extversion) FROM pg_extension),
         'database_bytes',pg_database_size(current_database()),
         'cluster_wal_offset',pg_wal_lsn_diff(pg_current_wal_insert_lsn(),'0/0'),
         'synchronous_commit',current_setting('synchronous_commit'),
         'fsync',current_setting('fsync'))"
    ).fetch_one(conn).await?)
}

pub(super) fn report(mut evidence: Value) -> Result<()> {
    evidence["image"] = Value::from(IMAGE);
    let directory = PathBuf::from(env::var("TEST_UNDECLARED_OUTPUTS_DIR")?);
    fs::write(
        directory.join("storage.json"),
        serde_json::to_vec_pretty(&evidence)?,
    )?;
    Ok(())
}
