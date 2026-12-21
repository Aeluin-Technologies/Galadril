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
    let args = std::env::args_os().skip(1);
    match serve(args, &mut io::stdin().lock(), &mut io::stdout().lock()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::FAILURE,
    }
}

fn serve(
    args: impl IntoIterator<Item = std::ffi::OsString>,
    input: &mut impl io::Read,
    output: &mut impl io::Write,
) -> Result<()> {
    let mut args = args.into_iter();
    if let Some(flag) = args.next() {
        ensure!(flag == "--probe" && args.next().is_none(), "Invalid mode");
        return probe(input, output);
    }
    run(input, output)
}

/// Probe mode never connects to services or opens credential mounts.
fn probe(
    input: &mut impl io::Read,
    output: &mut impl io::Write,
) -> Result<()> {
    while let Some(request) = read(input)? {
        let Operation::Probe(bytes) = request.operation else {
            anyhow::bail!("Probe requires a projection");
        };
        let result = serde_json::from_slice::<gol::Binding>(&bytes)
            .map_err(anyhow::Error::from)
            .and_then(|pin| pin.validate("laboratory", None))
            .map(|()| protocol::Response::Data(Vec::new()));
        reply(output, request.opcode, result)?;
    }
    Ok(())
}

fn run(input: &mut impl io::Read, output: &mut impl io::Write) -> Result<()> {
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
    let result = runtime
        .block_on(Ports::connect())
        .and_then(|mut ports| process(&runtime, input, output, &mut ports));
    let shutdown = runtime.block_on(telemetry.shutdown_async());
    result.and(shutdown)
}

/// Drop the active trace and session before exporter shutdown on every exit.
fn process(
    runtime: &tokio::runtime::Runtime,
    input: &mut impl io::Read,
    output: &mut impl io::Write,
    ports: &mut impl protocol::Session,
) -> Result<()> {
    let mut context = protocol::Trace::default();
    while let Some(request) = read(input)? {
        let result =
            runtime.block_on(request.operation.execute(ports, &mut context));
        reply(output, request.opcode, result)?;
    }
    Ok(())
}
