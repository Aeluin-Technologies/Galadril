//! Separate controller and secret-free slot processes in distinct containers.
#![forbid(unsafe_code)]
mod adapters;
mod application;
mod bootstrap;
mod domain;

use anyhow::Result;
use galadril_telemetry::{ConfigureTelemetry, TelemetryConfig};

/// Offline issuer job. No network listener, slot or caller keys are needed.
/// The operator supplies a reviewed scope on stdin and protects the output.
fn approve_sealed() -> Result<()> {
    use std::io::Read;

    use galadril_execution_protocol::Key;
    use galadril_execution_protocol::sealed::Scope;
    let mut bytes = Vec::new();
    std::io::stdin().lock().take(4097).read_to_end(&mut bytes)?;
    anyhow::ensure!(bytes.len() <= 4096, "Oversized scope");
    let scope: Scope = serde_json::from_slice(&bytes)?;
    let authority =
        Key::load(std::path::Path::new("/run/credentials/authority"))?;
    serde_json::to_writer(
        std::io::stdout().lock(),
        &scope.approve(&authority)?,
    )?;
    Ok(())
}

/// Select exactly one trusted role before opening any sockets.
#[tokio::main(worker_threads = 2)]
async fn main() -> Result<()> {
    match std::env::args().nth(1).as_deref() {
        Some("approve-sealed") => approve_sealed(),
        Some("control") => {
            let telemetry = TelemetryConfig::Binary {
                name: "galadril-execution",
                version: env!("CARGO_PKG_VERSION"),
            }
            .configure()?;
            let served = bootstrap::serve().await;
            served.and(telemetry.shutdown_async().await)
        },
        #[cfg(target_os = "linux")]
        Some("slot") => adapters::slot::serve().await,
        _ => anyhow::bail!("Expected control, approve-sealed or Linux slot"),
    }
}
