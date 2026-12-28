//! Independent publication-domain schedules with competing retries.

mod interrupt;
pub mod support;

use std::time::Duration;

use anyhow::{Result, ensure};
use eskg_postgres::Action;
use eskg_storage_fixture::{connect, crash_and_reopen, report, start};
use serde_json::json;
use support::{Host, command, submit};
use tokio::time::timeout;

#[tokio::test]
async fn restart_database_at_each_publication_boundary() -> Result<()> {
    let (container, mut options) = start().await?;
    let mut observer = connect(&options).await?;
    support::install(&mut observer).await?;
    for boundary in 0..10 {
        timeout(Duration::from_secs(90), async {
            let mut stalled = Vec::new();
            for tenant in 0..10 {
                let seed = boundary * 10 + tenant;
                let writer =
                    interrupt::stalled(&options, &mut observer, seed).await?;
                stalled.push(writer);
            }
            options = crash_and_reopen(&container).await?;
            for writer in stalled {
                writer.terminate().await?;
            }
            observer = connect(&options).await?;
            for tenant in 0..10 {
                interrupt::verify_recovery(
                    &options,
                    &mut observer,
                    boundary * 10 + tenant,
                )
                .await?;
            }
            Ok::<(), anyhow::Error>(())
        })
        .await??;
    }
    for seed in 0..100 {
        let value = submit(
            &mut observer,
            &Host::open(),
            &command(seed)?,
            Action::Read,
        )
        .await?;
        ensure!(matches!(value, eskg_postgres::State::Active(_)));
    }
    println!(
        "{}",
        json!({"control":"database_restart","kills":10,"recovered":100,"tenants":10})
    );
    Ok(())
}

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
