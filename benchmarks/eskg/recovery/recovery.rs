//! SIGKILL and retry controls for the existing Vision transaction boundary.

mod effect;
mod oracle;
mod schedule;

use std::time::Duration;

use anyhow::{Context, Result, ensure};
use effect::Case;
use eskg_storage_fixture::{connect, report, start};
use serde_json::json;
use sqlx::PgConnection;
use tokio::time::timeout;

#[tokio::test]
async fn one_hundred_writer_deaths() -> Result<()> {
    timeout(Duration::from_secs(720), run()).await?
}

async fn run() -> Result<()> {
    let (_database, options) = start().await?;
    let mut observer = connect(&options).await?;
    initialize(&mut observer).await?;
    let mut schedules = Vec::new();
    for seed in 0..100 {
        let case = Case::new(seed)?;
        let outcome = timeout(
            Duration::from_secs(30),
            schedule::exercise(&options, &mut observer, case),
        )
        .await
        .with_context(|| format!("timeout at seed {seed}"))?
        .with_context(|| format!("recovery failed at seed {seed}"))?;
        let expected = usize::from(!case.commits());
        ensure!(
            outcome.applied == expected,
            "wrong retry count at seed {seed}"
        );
        schedules.push(json!({
            "seed": seed, "rows": case.rows(), "cut": format!("{:?}", case.cut()),
            "signal": outcome.signal, "blocked_contenders": outcome.waiters,
            "applied_by_retries": outcome.applied, "reconciled": 2 - outcome.applied,
            "conflicting_retry_rejected": true,
            "recovery_ns": outcome.recovery_ns,
        }));
    }
    oracle::recheck(&mut observer).await?;
    ensure!(schedules.len() == 100);
    report(json!({
        "version": 1, "control": "vision_sink_process_death",
        "tenants": 10, "schedules": schedules,
    }))
}

async fn initialize(conn: &mut PgConnection) -> Result<()> {
    let durable: bool = sqlx::query_scalar(
        "SELECT current_setting('fsync') = 'on' AND current_setting('synchronous_commit') = 'on'"
    ).fetch_one(&mut *conn).await?;
    ensure!(durable);
    sqlx::query("SELECT create_vlabel('storage_fixture', 'Event')")
        .execute(conn)
        .await?;
    Ok(())
}
