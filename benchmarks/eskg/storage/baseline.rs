//! Private PostgreSQL and AGE controls on Vision's migrated schema.

mod contention;
mod recovery;
mod traversal;

use std::time::Duration;

use anyhow::{Result, ensure};
use eskg_storage_fixture as fixture;
use serde_json::json;

#[tokio::test]
async fn migrated_storage_baseline() -> Result<()> {
    tokio::time::timeout(Duration::from_secs(480), run()).await?
}

async fn run() -> Result<()> {
    let (_container, options) = fixture::start().await?;
    let mut observer = fixture::connect(&options).await?;
    let before = fixture::metadata(&mut observer).await?;
    traversal::seed(&mut observer).await?;
    fixture::check_isolation(&mut observer).await?;
    let reads = traversal::measure(&mut observer).await?;
    let replay = recovery::measure(&options, &mut observer).await?;

    let alone =
        contention::measure(&options, contention::Control::Alone).await?;
    let shared =
        contention::measure(&options, contention::Control::Tenant).await?;
    let separate =
        contention::measure(&options, contention::Control::Domain).await?;
    ensure!(alone.visible == contention::Visible::published());
    ensure!(shared.visible == contention::Visible::Blocked);
    ensure!(separate.visible == alone.visible);

    fixture::report(json!({
        "version": 1,
        "before": before,
        "after": fixture::metadata(&mut observer).await?,
        "reads": reads,
        "replay": replay,
        "visible_writer": {
            "alone": alone.metrics,
            "tenant": shared.metrics,
            "domain": separate.metrics,
        }
    }))
}
