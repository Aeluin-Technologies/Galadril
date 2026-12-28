//! A committed correction fences current reads before its activation.

use std::time::Duration;

use anyhow::{Context, Result, ensure};
use eskg_postgres::{
    Action, Command, Head, PgCurrentWrite, PgJournal, Stage, State, transact,
};
use eskg_storage_fixture::{connect, start};
use sqlx::{Connection, PgConnection};
use tokio::time::timeout;

use super::support::{Host, command, install, proposal, submit};
use super::{wait_for_blocker, withdraw};

async fn pid(conn: &mut PgConnection) -> Result<i32> {
    Ok(sqlx::query_scalar("SELECT pg_backend_pid()")
        .fetch_one(conn)
        .await?)
}

// Observe from a separate session before the refused connection can
// flush any deferred rollback on its next request.
async fn require_released(
    operator: &mut PgConnection,
    session: i32,
) -> Result<()> {
    let held: bool = sqlx::query_scalar(
        "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=$1
            AND relation='eskg.frontier'::regclass AND granted)",
    )
    .bind(session)
    .fetch_one(operator)
    .await?;
    ensure!(!held, "refused session still holds the frontier");
    Ok(())
}

fn head(state: &State) -> Result<Head> {
    let State::Active(receipt) = state else {
        anyhow::bail!("missing activation")
    };
    Ok(receipt.head)
}

async fn race(
    operator: &mut PgConnection,
    writer: &mut PgConnection,
    reader: &mut PgConnection,
    host: &Host,
    original: &Command,
    correction: &Command,
    retry: Action<'_>,
) -> Result<State> {
    let owner = pid(operator).await?;
    let recording = pid(writer).await?;
    let reading = pid(reader).await?;
    let mut gate = operator.begin().await?;
    // SHARE permits lookups but holds the pending INSERT after the writer
    // has locked the frontier. The frontier itself has not changed.
    sqlx::query("LOCK TABLE eskg.pending IN SHARE MODE")
        .execute(&mut *gate)
        .await?;
    let compete = async {
        wait_for_blocker(&mut gate, owner, recording).await?;
        let release = async {
            wait_for_blocker(&mut gate, recording, reading).await?;
            gate.commit().await
        };
        let replay = async {
            match retry {
                Action::Record | Action::Activate(_) => {
                    transact(
                        &mut PgCurrentWrite(reader),
                        host,
                        original,
                        retry,
                    )
                    .await
                },
                Action::Read | Action::ReadCurrent(_) => {
                    transact(&mut PgJournal(reader), host, original, retry)
                        .await
                },
            }
        };
        let (released, attempt) = tokio::join!(release, replay);
        released?;
        ensure!(attempt.is_err(), "served a superseded head");
        Ok::<(), anyhow::Error>(())
    };
    let (observed, recorded) = tokio::join!(
        compete,
        submit(writer, host, correction, Action::Record)
    );
    observed?;
    recorded
}

#[tokio::test]
async fn current_reads_serialize_with_unpublished_corrections() -> Result<()> {
    let (_container, options) = start().await?;
    let mut reader = connect(&options).await?;
    let mut writer = connect(&options).await?;
    let mut operator = PgConnection::connect_with(
        &options.username("postgres").password("postgres"),
    )
    .await?;
    install(&mut operator).await?;
    let writing = pid(&mut writer).await?;
    let host = Host::open();
    for seed in 0..100 {
        let first = command(seed)?;
        let input = submit(&mut writer, &host, &first, Action::Record).await?;
        let result = proposal(input.recorded_at())?;
        let publish = Action::Activate(&result);
        let active = submit(&mut writer, &host, &first, publish).await?;
        let mut next = command(seed + 100)?;
        next.scope.domain = first.scope.domain.clone();
        next.request = next.business.clone();
        next.expected = head(&active)?;
        let current = Action::ReadCurrent(next.expected);

        // Cross 1..=10 current reads with 1..=10 recovery attempts on a
        // different session. Each pair selects a distinct tenant/domain.
        for _ in 0..=seed / 10 {
            let read = submit(&mut reader, &host, &first, current).await?;
            ensure!(read == active);
        }
        let pending = timeout(
            Duration::from_secs(4),
            race(
                &mut operator,
                &mut writer,
                &mut reader,
                &host,
                &first,
                &next,
                current,
            ),
        )
        .await
        .with_context(|| format!("lock chain timed out for seed {seed}"))??;
        ensure!(matches!(pending, State::Recorded(_)));
        for _ in 0..=seed % 10 {
            let retry =
                submit(&mut reader, &host, &next, Action::Record).await?;
            ensure!(retry == pending);
        }
        ensure!(submit(&mut reader, &host, &first, current).await.is_err());
        let prior = submit(&mut reader, &host, &first, Action::Read).await?;
        ensure!(prior == active);

        let update = proposal(pending.recorded_at())?;
        let activate = Action::Activate(&update);
        let revised = submit(&mut reader, &host, &next, activate).await?;
        let latest = Action::ReadCurrent(head(&revised)?);
        ensure!(submit(&mut writer, &host, &next, latest).await? == revised);
        ensure!(submit(&mut writer, &host, &first, latest).await.is_err());
        require_released(&mut operator, writing).await?;
        withdraw(
            &mut reader,
            &next,
            latest,
            &[Stage::Locked, Stage::Commit],
            &[1, 2, 0, 2, 4, 2, 2],
        )
        .await?;
    }
    let summary = serde_json::json!({
        "control": "current_read_correction",
        "tenants": 10,
        "blocked_reads": 100,
        "withdrawals": 400,
        "denied_retries": 400
    });
    println!("{summary}");
    Ok(())
}

#[tokio::test]
async fn current_write_retries_wait_for_recorded_corrections() -> Result<()> {
    let (_container, options) = start().await?;
    let mut retrying = connect(&options).await?;
    let mut writer = connect(&options).await?;
    let mut operator = PgConnection::connect_with(
        &options.username("postgres").password("postgres"),
    )
    .await?;
    install(&mut operator).await?;
    let waiting = pid(&mut retrying).await?;
    let host = Host::open();
    for seed in 0..20 {
        let first = command(seed)?;
        let input = submit(&mut writer, &host, &first, Action::Record).await?;
        let result = proposal(input.recorded_at())?;
        let publish = Action::Activate(&result);
        let active = submit(&mut writer, &host, &first, publish).await?;
        let retry = if seed < 10 { Action::Record } else { publish };
        let mut next = command(seed + 20)?;
        next.scope.domain = first.scope.domain.clone();
        next.request = next.business.clone();
        next.expected = head(&active)?;
        let replay =
            transact(&mut PgCurrentWrite(&mut retrying), &host, &first, retry)
                .await?;
        ensure!(replay == active);
        for read in [Action::Read, Action::ReadCurrent(next.expected)] {
            ensure!(
                transact(
                    &mut PgCurrentWrite(&mut retrying),
                    &host,
                    &first,
                    read
                )
                .await
                .is_err()
            );
        }
        let pending = timeout(
            Duration::from_secs(4),
            race(
                &mut operator,
                &mut writer,
                &mut retrying,
                &host,
                &first,
                &next,
                retry,
            ),
        )
        .await
        .with_context(|| {
            format!("write retry lock timeout for seed {seed}")
        })??;
        ensure!(matches!(pending, State::Recorded(_)));
        require_released(&mut operator, waiting).await?;
        ensure!(submit(&mut writer, &host, &first, retry).await? == active);
        ensure!(
            submit(&mut writer, &host, &next, Action::Record).await? ==
                pending
        );
        let candidate = proposal(pending.recorded_at())?;
        let latest = Action::Activate(&candidate);
        submit(&mut writer, &host, &next, latest).await?;
        let stale =
            transact(&mut PgCurrentWrite(&mut retrying), &host, &first, retry)
                .await;
        ensure!(stale.is_err());
    }
    println!("CURRENT_WRITE_RETRY blocked=20 settled=20 superseded=20");
    Ok(())
}
