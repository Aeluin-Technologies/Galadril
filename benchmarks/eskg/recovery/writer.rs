//! A disposable child with no database address outside the worker's loopback.

mod effect;

use std::io::{self, Read, Write};

use anyhow::{Result, ensure};
use effect::Case;
use eskg_storage_fixture::{connect, options, tenant};

fn checkpoint(marker: u8) -> Result<()> {
    let mut pipe = io::stdout().lock();
    pipe.write_all(&[marker])?;
    pipe.flush()?;
    let mut command = [0];
    io::stdin().read_exact(&mut command)?;
    ensure!(command == *b"C");
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let Some((port, seed)) = args.next().zip(args.next()) else {
        anyhow::bail!("missing fixture coordinates")
    };
    let case = Case::new(seed.parse()?)?;
    let mut writer = connect(&options("127.0.0.1", port.parse()?)).await?;
    let mut tx = tenant(&mut writer, &case.tenant()).await?;
    case.lock(&mut tx).await?;
    case.stage(&mut tx, Some(case.cut())).await?;
    checkpoint(b'S')?;
    ensure!(case.commits());
    tx.commit().await?;
    checkpoint(b'A')?;
    anyhow::bail!("unexpected second release")
}
