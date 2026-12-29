//! Ephemeral database, RLS subject, counters and private evidence.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::{env, fs};

use anyhow::{Result, ensure};
use serde_json::Value;
use sqlx::postgres::PgConnectOptions;
use sqlx::{Connection, PgConnection, Postgres, Transaction};
use testcontainers_modules::testcontainers::core::{
    IntoContainerPort, WaitFor,
};
use testcontainers_modules::testcontainers::runners::AsyncRunner;
use testcontainers_modules::testcontainers::{
    ContainerAsync, GenericImage, ImageExt,
};

const IMAGE: &str = "latest@sha256:b695275e4ae7fa776b2253d5ab58e83e2f306c10983ae06ecff3d452253d73a9";
const READY: &str = "database system is ready to accept connections";

/// Provision an isolated, migrated database on a disposable test worker.
///
/// # Errors
/// Rejects startup, connectivity and migration failures.
pub async fn start() -> Result<(ContainerAsync<GenericImage>, PgConnectOptions)>
{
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
    provision(&host, port).await?;
    Ok((container, options(&host, port)))
}

// Each rules_python launcher writes both SQLite data and a fixed pylcov.dat.
// Keep its working directory and source manifest intact for LCOV identities.
async fn provision(host: &str, port: u16) -> Result<()> {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let mut command =
        tokio::process::Command::new("benchmarks/eskg/storage/provision");
    command.kill_on_drop(true).arg(host).arg(port.to_string());
    let Some(root) = env::var_os("COVERAGE_DIR").filter(|p| !p.is_empty())
    else {
        ensure!(
            command.status().await?.success(),
            "Vision provisioning failed"
        );
        return Ok(());
    };

    let root = PathBuf::from(root);
    let name = format!(
        "provision-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let private = root.join(&name);
    fs::create_dir(&private)?;
    let database = private.join(".coverage");
    let status = command
        .env("COVERAGE_DIR", &private)
        .env("COVERAGE_FILE", &database)
        .status()
        .await?;
    ensure!(status.success(), "Vision provisioning failed");

    let report = private.join("pylcov.dat");
    if report.try_exists()? {
        let meta = fs::symlink_metadata(&report)?;
        ensure!(
            meta.is_file() && meta.len() > 0,
            "Invalid provisioning LCOV"
        );
        fs::hard_link(&report, root.join(format!("{name}.dat")))?;
        fs::remove_file(report)?;
    } else {
        // A Rust-only run can also provide COVERAGE_DIR. A configured
        // Python collector or evidence of its execution requires LCOV.
        let python_sources = env::var_os("COVERAGE_MANIFEST")
            .filter(|p| !p.is_empty())
            .map(fs::read_to_string)
            .transpose()?
            .is_some_and(|files| {
                files.lines().any(|f| {
                    Path::new(f.trim())
                        .extension()
                        .is_some_and(|ext| ext.eq_ignore_ascii_case("py"))
                })
            });
        ensure!(
            !python_sources &&
                !database.try_exists()? &&
                env::var_os("PYTHON_COVERAGE").is_none_or(|v| v.is_empty()),
            "Missing Python provisioning coverage"
        );
    }
    Ok(())
}

/// Build credentials for a disposable database on the test worker.
pub fn options(host: &str, port: u16) -> PgConnectOptions {
    PgConnectOptions::new()
        .host(host)
        .port(port)
        .username("galadril_app")
        .password("vision_contract")
        .database("galadril_dev")
}

/// Force-stop only the disposable test container and wait for WAL recovery.
///
/// # Errors
/// Rejects graceful exits, missing port bindings and unavailable roles.
pub async fn crash_and_reopen(
    container: &ContainerAsync<GenericImage>,
) -> Result<PgConnectOptions> {
    use std::time::Duration;

    container.stop_with_timeout(Some(0)).await?;
    ensure!(container.exit_code().await? == Some(137));
    container.start().await?;
    let host = container.get_host().await?.to_string();
    let port = container.get_host_port_ipv4(5432).await?;
    let next = options(&host, port);
    tokio::time::timeout(Duration::from_secs(30), async {
        loop {
            if let Ok(mut conn) = connect(&next).await {
                let ready: bool = sqlx::query_scalar(
                    "SELECT NOT pg_is_in_recovery() AND current_setting('fsync')='on'
                     AND current_setting('synchronous_commit')='on'"
                ).fetch_one(&mut conn).await?;
                ensure!(ready);
                return Ok::<(), anyhow::Error>(());
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }).await??;
    Ok(next)
}

/// Connect under the restricted application role.
///
/// # Errors
/// Fails on database errors or unexpected role privileges.
pub async fn connect(options: &PgConnectOptions) -> Result<PgConnection> {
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

/// Scope the next transaction to a fixture tenant.
///
/// # Errors
/// Fails if the transaction or local tenant binding cannot be established.
pub async fn tenant<'a>(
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

/// Probe application isolation on the migrated tables.
///
/// # Errors
/// Fails if a database operation or isolation assertion fails.
pub async fn check_isolation(conn: &mut PgConnection) -> Result<()> {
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

/// Record database versions and storage counters.
///
/// # Errors
/// Fails when the database cannot provide the requested counters.
pub async fn metadata(conn: &mut PgConnection) -> Result<Value> {
    Ok(sqlx::query_scalar(
        "SELECT jsonb_build_object('server',current_setting('server_version'),
         'extensions',(SELECT jsonb_object_agg(extname,extversion) FROM pg_extension),
         'database_bytes',pg_database_size(current_database()),
         'cluster_wal_offset',pg_wal_lsn_diff(pg_current_wal_insert_lsn(),'0/0'),
         'synchronous_commit',current_setting('synchronous_commit'),
         'fsync',current_setting('fsync'))"
    ).fetch_one(conn).await?)
}

/// Write private diagnostics to the current test's output directory.
///
/// # Errors
/// Fails if serialization or output storage is unavailable.
pub fn report(mut evidence: Value) -> Result<()> {
    let fields = evidence.as_object_mut().ok_or_else(|| {
        anyhow::anyhow!("storage diagnostics must be an object")
    })?;
    fields.insert("image".to_owned(), Value::from(IMAGE));
    let directory = PathBuf::from(env::var("TEST_UNDECLARED_OUTPUTS_DIR")?);
    fs::write(
        directory.join("storage.json"),
        serde_json::to_vec_pretty(&evidence)?,
    )?;
    Ok(())
}
