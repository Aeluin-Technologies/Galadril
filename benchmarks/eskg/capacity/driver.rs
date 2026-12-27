//! Exercise the full client on a disposable migrated fixture.

use std::{env, time::Duration};

use anyhow::{Result, ensure};
use eskg_storage_fixture::{
    check_isolation, connect, metadata, report, start,
};
use serde_json::json;
use tokio::{process::Command, time::timeout};

#[tokio::test]
async fn durable_indexed_population() -> Result<()> {
    let mode = env::var("POPULATION")?;
    ensure!(matches!(mode.as_str(), "github" | "smoke"));
    let (_database, options) = start().await?;
    let mut observer = connect(&options).await?;
    check_isolation(&mut observer).await?;
    let before = metadata(&mut observer).await?;
    let mut worker = Command::new("benchmarks/eskg/capacity/client");
    worker
        .arg(mode)
        .arg(options.get_port().to_string())
        .kill_on_drop(true);
    let status = timeout(Duration::from_secs(5400), worker.status()).await??;
    report(json!({"before":before,"after":metadata(&mut observer).await?}))?;
    ensure!(status.success(), "capacity projection failed");
    Ok(())
}
