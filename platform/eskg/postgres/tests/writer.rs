//! Disposable writer blocked at deterministic protocol boundaries.

pub mod support;

use anyhow::{Result, ensure};
use eskg_postgres::Action;
use eskg_storage_fixture::{connect, options};
use support::{Host, command, proposal, submit};

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let Some((port, seed)) = args.next().zip(args.next()) else {
        anyhow::bail!("missing case")
    };
    let seed: u8 = seed.parse()?;
    ensure!(seed < 100);
    let request = command(seed)?;
    let host = Host::child(seed / 10);
    let mut conn = connect(&options("127.0.0.1", port.parse()?)).await?;
    let pending = submit(&mut conn, &host, &request, Action::Record).await?;
    let result = proposal(pending.recorded_at())?;
    submit(&mut conn, &host, &request, Action::Activate(&result)).await?;
    support::checkpoint(b'A')?;
    anyhow::bail!("unexpected release")
}
