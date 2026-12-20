//! Separate controller and secret-free slot processes in distinct containers.
#![forbid(unsafe_code)]
mod adapters;
mod application;
mod bootstrap;
mod domain;

use anyhow::Result;
use galadril_telemetry::{ConfigureTelemetry, TelemetryConfig};

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<()> {
    match std::env::args().nth(1).as_deref() {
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
        _ => anyhow::bail!("Expected control or Linux slot"),
    }
}
