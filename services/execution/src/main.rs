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
fn approve_sealed(
    input: impl std::io::Read,
    output: impl std::io::Write,
    authority: &galadril_execution_protocol::Key,
) -> Result<()> {
    use std::io::Read;

    use galadril_execution_protocol::sealed::Scope;
    let mut bytes = Vec::new();
    input.take(4097).read_to_end(&mut bytes)?;
    anyhow::ensure!(bytes.len() <= 4096, "Oversized scope");
    let scope: Scope = serde_json::from_slice(&bytes)?;
    serde_json::to_writer(output, &scope.approve(authority)?)?;
    Ok(())
}

/// Keep the issuer private even when no controller is installed.
fn issue() -> Result<()> {
    let authority = galadril_execution_protocol::Key::load(
        std::path::Path::new("/run/credentials/authority"),
    )?;
    approve_sealed(
        std::io::stdin().lock(),
        std::io::stdout().lock(),
        &authority,
    )
}

/// Flush telemetry on both normal shutdown and failed bootstrap.
async fn control() -> Result<()> {
    let telemetry = TelemetryConfig::Binary {
        name: "galadril-execution",
        version: env!("CARGO_PKG_VERSION"),
    }
    .configure()?;
    let served = bootstrap::serve().await;
    served.and(telemetry.shutdown_async().await)
}

/// Select exactly one trusted role before opening any sockets.
#[tokio::main(worker_threads = 2)]
async fn main() -> Result<()> {
    match std::env::args().nth(1).as_deref() {
        Some("approve-sealed") => issue(),
        Some("control") => control().await,
        #[cfg(target_os = "linux")]
        Some("slot") => adapters::slot::serve().await,
        _ => anyhow::bail!("Expected control, approve-sealed or Linux slot"),
    }
}

#[cfg(test)]
mod tests {
    use std::io::Read;

    use anyhow::Result;
    use galadril_execution_protocol::Key;
    use galadril_execution_protocol::sealed::Permit;

    /// A rejected offline approval must leave the output stream untouched.
    #[test]
    fn offline_issuer_never_emits_an_unreviewed_permit() -> Result<()> {
        let directory = tempfile::tempdir()?;
        let key_path = directory.path().join("authority");
        let mut bytes = [0; 32];
        std::fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
        std::fs::write(&key_path, bytes)?;
        let key = Key::load(&key_path)?;
        let mut output = Vec::new();
        for bad in [vec![0; 4097], b"{}".to_vec()] {
            assert!(
                super::approve_sealed(bad.as_slice(), &mut output, &key)
                    .is_err()
            );
            assert!(output.is_empty());
        }
        let now = u64::try_from(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_millis(),
        )?;
        let input = serde_json::to_vec(&serde_json::json!({
            "service":"vision","tenant":"lab","artifact":vec![1;32],"authorization":vec![2;32],"expires_at_ms":now+30000,"cpu_millis":500,"memory_bytes":4096
        }))?;
        super::approve_sealed(input.as_slice(), &mut output, &key)?;
        let _: Permit = serde_json::from_slice(&output)?;
        Ok(())
    }
}
