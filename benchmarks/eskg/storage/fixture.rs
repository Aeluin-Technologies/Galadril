//! Ephemeral database, RLS subject, counters and private evidence.

use std::io::{ErrorKind, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::{env, fs};

use anyhow::{Context, Result, ensure};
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

    let cwd = env::current_dir()?;
    let root = Location::Coverage.checked(&cwd, Path::new(&root))?;
    let manifest = env::var_os("COVERAGE_MANIFEST")
        .filter(|p| !p.is_empty())
        .map(|path| Location::Manifest.checked(&cwd, Path::new(&path)))
        .transpose()?;
    if let Some(path) = &manifest {
        command.env("COVERAGE_MANIFEST", path);
    }
    let name = format!(
        "provision-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let private = root.join(&name);
    fs::DirBuilder::new().mode(0o700).create(&private)?;
    let database = private.join(".coverage");
    let status = command
        .env("COVERAGE_DIR", &private)
        .env("COVERAGE_FILE", &database)
        .status()
        .await?;
    ensure!(status.success(), "Vision provisioning failed");

    collect(&root, &name, &private, manifest.as_deref())
}

// A Rust-only run can also provide COVERAGE_DIR. A configured Python
// collector or evidence of its execution requires an actual LCOV file.
fn collect(
    root: &Path,
    name: &str,
    private: &Path,
    manifest: Option<&Path>,
) -> Result<()> {
    ensure!(
        fs::symlink_metadata(private)?.is_dir(),
        "Invalid provisioning directory"
    );
    let report = private.join("pylcov.dat");
    if has_report(&report)? {
        fs::hard_link(&report, root.join(format!("{name}.dat")))?;
        fs::remove_file(report)?;
    } else {
        let marker = fs::symlink_metadata(private.join(".coverage"));
        ensure!(
            !python_instrumented(manifest)? &&
                matches!(marker, Err(error) if error.kind() == ErrorKind::NotFound) &&
                env::var_os("PYTHON_COVERAGE").is_none_or(|v| v.is_empty()),
            "Missing Python provisioning coverage"
        );
    }
    Ok(())
}

fn python_instrumented(manifest: Option<&Path>) -> Result<bool> {
    Ok(manifest
        .map(fs::read_to_string)
        .transpose()?
        .is_some_and(|files| {
            files.lines().any(|f| {
                Path::new(f.trim())
                    .extension()
                    .is_some_and(|ext| ext.eq_ignore_ascii_case("py"))
            })
        }))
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
    let directory = Location::Evidence.checked(
        &env::current_dir()?,
        Path::new(&env::var("TEST_UNDECLARED_OUTPUTS_DIR")?),
    )?;
    write_evidence(
        &directory.join("storage.json"),
        &serde_json::to_vec_pretty(&evidence)?,
    )?;
    Ok(())
}

#[derive(Clone, Copy)]
enum Location {
    Coverage,
    Manifest,
    Evidence,
}

impl Location {
    // The launcher controls cwd. Derive the target independently, then
    // use the environment only as a consistency check. No sharded layout.
    fn expected(self, cwd: &Path) -> Result<PathBuf> {
        let runfiles = cwd.parent().context("Missing runfiles")?;
        ensure!(
            cwd.ends_with("_main") &&
                runfiles.extension().is_some_and(|s| s == "runfiles"),
            "Unexpected Bazel working directory"
        );
        Ok(match self {
            Self::Manifest => runfiles.with_extension("instrumented_files"),
            Self::Coverage => test_logs(runfiles)?.join("_coverage"),
            Self::Evidence => test_logs(runfiles)?.join("test.outputs"),
        })
    }

    fn checked(self, cwd: &Path, supplied: &Path) -> Result<PathBuf> {
        let expected = self.expected(cwd)?;
        ensure!(
            expected.as_os_str() == supplied.as_os_str() &&
                expected.canonicalize()? == expected,
            "Unexpected storage fixture location"
        );
        let metadata = fs::symlink_metadata(&expected)?;
        ensure!(
            match self {
                Self::Manifest => metadata.is_file(),
                Self::Coverage | Self::Evidence => metadata.is_dir(),
            },
            "Invalid storage fixture file type"
        );
        Ok(expected)
    }
}

fn test_logs(runfiles: &Path) -> Result<PathBuf> {
    for ancestor in runfiles.ancestors() {
        if ancestor.ends_with("bin") &&
            let Some(cfg) = ancestor.parent() &&
            cfg.parent().is_some_and(|p| p.ends_with("bazel-out"))
        {
            let target = runfiles.strip_prefix(ancestor)?.with_extension("");
            return Ok(cfg.join("testlogs").join(target));
        }
    }
    anyhow::bail!("Expected Bazel binary directory")
}

fn write_evidence(path: &Path, bytes: &[u8]) -> Result<()> {
    fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?
        .write_all(bytes)?;
    Ok(())
}

fn has_report(report: &Path) -> Result<bool> {
    let meta = match fs::symlink_metadata(report) {
        Ok(meta) => meta,
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error.into()),
    };
    ensure!(
        meta.is_file() && meta.len() > 0,
        "Invalid provisioning LCOV"
    );
    Ok(true)
}

#[cfg(test)]
mod tests {
    use std::os::unix::fs::symlink;

    use super::*;

    #[test]
    fn bind_the_actual_bazel_output_once() -> Result<()> {
        ensure!(report(Value::Null).is_err());
        report(serde_json::json!({"control": true}))?;
        ensure!(report(serde_json::json!({"control": false})).is_err());
        let target = Location::Evidence.expected(&env::current_dir()?)?;
        let data = fs::read(target.join("storage.json"))?;
        let original: Value = serde_json::from_slice(&data)?;
        ensure!(original.get("control") == Some(&Value::Bool(true)));
        Ok(())
    }

    #[test]
    fn accept_only_the_physical_test_layout() -> Result<()> {
        let home = tempfile::tempdir()?;
        let root = home.path().canonicalize()?;
        let cfg = root.join("bazel-out/k8-fastbuild");
        let cwd = cfg.join("bin/pkg/test.runfiles/_main");
        let logs = cfg.join("testlogs/pkg/test");
        let coverage = logs.join("_coverage");
        let outputs = logs.join("test.outputs");
        let manifest = cfg.join("bin/pkg/test.instrumented_files");
        for path in [&cwd, &coverage, &outputs] {
            fs::create_dir_all(path)?;
        }
        fs::write(&manifest, "provision.py\n")?;
        for (role, good) in [
            (Location::Coverage, &coverage),
            (Location::Manifest, &manifest),
            (Location::Evidence, &outputs),
        ] {
            ensure!(role.checked(&cwd, good)? == *good);
            ensure!(role.checked(&cwd, &root).is_err());
            ensure!(role.checked(&root, good).is_err());
        }
        ensure!(Location::Coverage.checked(&cwd, &outputs).is_err());
        ensure!(Location::Evidence.checked(&cwd, &coverage).is_err());
        let traversal = outputs.join("../_coverage");
        ensure!(Location::Coverage.checked(&cwd, &traversal).is_err());
        let physical = root.join("actual");
        fs::rename(&logs, &physical)?;
        symlink(&physical, &logs)?;
        ensure!(Location::Coverage.checked(&cwd, &coverage).is_err());
        ensure!(Location::Evidence.checked(&cwd, &outputs).is_err());
        fs::remove_file(&manifest)?;
        symlink(&outputs, &manifest)?;
        ensure!(Location::Manifest.checked(&cwd, &manifest).is_err());
        Ok(())
    }

    #[test]
    fn collect_only_complete_reports_without_replacement() -> Result<()> {
        let home = tempfile::tempdir()?;
        let root = home.path();
        let private = root.join("first");
        fs::create_dir(&private)?;
        let manifest = root.join("manifest");
        ensure!(!python_instrumented(None)?);
        fs::write(&manifest, "worker.rs\n")?;
        ensure!(!python_instrumented(Some(&manifest))?);
        fs::write(&manifest, "provision.py\n")?;
        ensure!(collect(root, "first", &private, Some(&manifest)).is_err());
        let report = private.join("pylcov.dat");
        let archive = root.join("first.dat");
        fs::write(&report, "SF:provision.py\n")?;
        collect(root, "first", &private, Some(&manifest))?;
        ensure!(!report.try_exists()?);
        fs::write(&report, "second")?;
        ensure!(collect(root, "first", &private, Some(&manifest)).is_err());
        ensure!(fs::read(archive)? == b"SF:provision.py\n");
        ensure!(fs::read(report)? == b"second");
        Ok(())
    }

    #[test]
    fn reject_a_dangling_python_marker_without_lcov() -> Result<()> {
        let home = tempfile::tempdir()?;
        let root = home.path();
        let private = root.join("private");
        fs::create_dir(&private)?;
        symlink(root.join("missing"), private.join(".coverage"))?;
        ensure!(collect(root, "first", &private, None).is_err());
        Ok(())
    }

    #[test]
    fn preserve_evidence_and_reject_broken_coverage_links() -> Result<()> {
        let home = tempfile::tempdir()?;
        let path = home.path().join("storage.json");
        write_evidence(&path, b"prior")?;
        ensure!(write_evidence(&path, b"next").is_err());
        ensure!(fs::read(path)? == b"prior");
        let report = home.path().join("pylcov.dat");
        ensure!(!has_report(&report)?);
        symlink(home.path().join("missing"), &report)?;
        ensure!(has_report(&report).is_err());
        fs::remove_file(&report)?;
        fs::write(&report, "")?;
        ensure!(has_report(&report).is_err());
        fs::write(&report, "SF:provision.py\n")?;
        ensure!(has_report(&report)?);
        Ok(())
    }
}
