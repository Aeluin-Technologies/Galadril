//! Independent publication-domain schedules with competing retries.

mod interrupt;
pub mod support;

use std::time::Duration;

use anyhow::{Result, ensure};
use eskg_postgres::Action;
use eskg_storage_fixture::{connect, report, start};
use serde_json::json;
use support::{Host, command, submit};
use tokio::time::timeout;

#[tokio::test]
async fn one_hundred_publication_crashes() -> Result<()> {
    let (_container, options) = start().await?;
    let mut observer = connect(&options).await?;
    support::install(&mut observer).await?;
    for seed in 0..100 {
        timeout(
            Duration::from_secs(30),
            interrupt::exercise(&options, &mut observer, seed),
        )
        .await??;
    }
    for seed in 0..100 {
        let request = command(seed)?;
        let value =
            submit(&mut observer, &Host::open(), &request, Action::Read)
                .await?;
        ensure!(matches!(value, eskg_postgres::State::Active(_)));
    }
    report(
        json!({"control":"eskg_publication","killed":100,"races":100,"tenants":10}),
    )
}
