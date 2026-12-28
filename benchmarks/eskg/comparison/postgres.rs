//! Full PostgreSQL snapshots sharing a single checked GOL input stream.

use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use eskg_storage_fixture::{connect, start};
use sha2::{Digest, Sha256};
use sqlx::PgConnection;
use tokio::process::Command;

const PREFIXES: usize = 80_000;
const HEADER: &str = "seed,step,edge,opposed,reach,refuted,extensions";

#[test]
fn rejects_partial_reordered_or_invalid_rows() {
    for row in ["", "1,1,1,1,1,1,1", "0,1,1,1,1,1,-1"] {
        assert!(parse(&format!("{HEADER}\n{row}")).is_err());
    }
}

#[tokio::test]
async fn postgres_matches_every_signed_prefix() -> Result<()> {
    tokio::time::timeout(Duration::from_secs(2400), run()).await?
}

struct Frame {
    edge: i32,
    opposed: i32,
    reach: i32,
    refuted: i32,
    extensions: u64,
}

fn parse(input: &str) -> Result<Vec<Frame>> {
    let mut rows = input.lines();
    ensure!(rows.next() == Some(HEADER), "missing oracle schema");
    let mut result = Vec::with_capacity(PREFIXES);
    for (index, line) in rows.enumerate() {
        let mut columns = line.split(',');
        let mut next = || columns.next().context("missing column");
        ensure!(
            index < PREFIXES &&
                next()?.parse::<usize>()? == index / 8 &&
                next()?.parse::<usize>()? == index % 8 + 1,
            "wrong case"
        );
        let frame = Frame {
            edge: i32::from(next()?.parse::<u16>()?),
            opposed: i32::from(next()?.parse::<u16>()?),
            reach: i32::from(next()?.parse::<u16>()?),
            refuted: i32::from(next()?.parse::<u16>()?),
            extensions: next()?.parse()?,
        };
        ensure!(columns.next().is_none(), "extra column");
        result.push(frame);
    }
    ensure!(result.len() == PREFIXES, "incomplete oracle");
    Ok(result)
}

async fn run() -> Result<()> {
    let export = Command::new("benchmarks/eskg/reasoning/baseline")
        .arg("--corpus")
        .kill_on_drop(true)
        .output()
        .await?;
    ensure!(export.status.success(), "GOL corpus failed");
    let corpus = parse(std::str::from_utf8(&export.stdout)?)?;
    let digest = Sha256::digest(&export.stdout);
    ensure!(
        format!("{digest:x}") == include_str!("oracle.sha256").trim(),
        "GOL corpus changed"
    );
    let (_database, options) = start().await?;
    let mut conn = connect(&options).await?;
    let version: String = sqlx::query_scalar("SHOW server_version")
        .fetch_one(&mut conn)
        .await?;
    let mut elapsed = Duration::ZERO;
    let mut processed = 0;
    for batch in corpus.chunks(1024) {
        elapsed += compare(&mut conn, batch, processed).await?;
        processed += batch.len();
    }
    ensure!(processed == PREFIXES);
    println!(
        "PostgreSQL {version} frames={processed} corpus_sha256={digest:x} query_ns={}",
        elapsed.as_nanos()
    );
    Ok(())
}

async fn compare(
    conn: &mut PgConnection,
    batch: &[Frame],
    offset: usize,
) -> Result<Duration> {
    let edges: Vec<_> = batch.iter().map(|frame| frame.edge).collect();
    let opposed: Vec<_> = batch.iter().map(|frame| frame.opposed).collect();
    let start = Instant::now();
    let rows = sqlx::query_as::<_, (i64, i32, i32, i64, i32, i32)>(
        include_str!("paths.sql"),
    )
    .bind(edges)
    .bind(opposed)
    .fetch_all(conn)
    .await?;
    let duration = start.elapsed();
    ensure!(rows.len() == batch.len(), "missing frame");
    for (index, (row, frame)) in rows.into_iter().zip(batch).enumerate() {
        let (position, reach, refuted, extensions, seeds, negatives) = row;
        ensure!(
            usize::try_from(position)? == index + 1 &&
                reach == frame.reach &&
                refuted == frame.refuted &&
                u64::from_be_bytes(extensions.to_be_bytes()) ==
                    frame.extensions &&
                seeds == frame.edge &&
                negatives == frame.opposed,
            "mismatch at prefix {}",
            offset + index
        );
    }
    Ok(duration)
}
