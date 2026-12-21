//! Private Rust bindings for a single supervised Bronze acquisition session.
#![deny(unsafe_code, missing_docs)]

mod gol;
mod ports;
mod protocol;

use std::io;
use std::process::ExitCode;

use anyhow::{Result, ensure};
use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
use tokio::runtime::Builder;

use crate::ports::Ports;
use crate::protocol::{Operation, read, reply};

fn main() -> ExitCode {
    // No transport exception, user input or private evidence reaches stderr.
    match serve() {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}

fn serve() -> Result<()> {
    let mut args = std::env::args_os().skip(1);
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    if let Some(flag) = args.next() {
        ensure!(flag == "--probe" && args.next().is_none(), "Invalid mode");
        while let Some(request) = read(&mut input)? {
            let Operation::Probe(bytes) = request.operation else {
                anyhow::bail!("Probe requires a projection");
            };
            let result = serde_json::from_slice::<gol::Binding>(&bytes)
                .map_err(anyhow::Error::from)
                .and_then(|pin| pin.validate("laboratory", None))
                .map(|()| protocol::Response::Data(Vec::new()));
            reply(&mut output, request.opcode, result)?;
        }
        return Ok(());
    }

    // Only the owning OS thread blocks on a pipe. Network tasks use Tokio
    // workers. There is one outstanding call and no additional work queue.
    let runtime = Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()?;
    let telemetry = {
        let _entered = runtime.enter();
        TelemetryConfig::Binary {
            name: "galadril-intake",
            version: env!("CARGO_PKG_VERSION"),
        }
        .configure()?
    };
    let result = process(&runtime, &mut input, &mut output);
    let shutdown = runtime.block_on(telemetry.shutdown_async());
    result.and(shutdown)
}

/// Drop the active trace and session before exporter shutdown on every exit.
fn process(
    runtime: &tokio::runtime::Runtime,
    input: &mut impl io::Read,
    output: &mut impl io::Write,
) -> Result<()> {
    let mut ports = runtime.block_on(Ports::connect())?;
    let mut context = protocol::Trace::default();
    while let Some(request) = read(input)? {
        let result = runtime
            .block_on(request.operation.execute(&mut ports, &mut context));
        reply(output, request.opcode, result)?;
    }
    Ok(())
}
