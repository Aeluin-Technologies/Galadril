//! One-shot native client for non-Rust application hosts. This process
//! authenticates an opaque stdin frame and never loads or executes its
//! content.
#![forbid(unsafe_code)]
use std::io::{Read, Write};
use std::path::Path;

use anyhow::{Result, ensure};
use galadril_execution_protocol::client::{Client, configured_endpoint};
use galadril_execution_protocol::proto::Demand;
use galadril_execution_protocol::sealed::Permit;
use serde::Deserialize;

const MAX_FRAME: usize = 1024 * 1024;

/// Trusted host metadata. No value can select an executable or a profile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Metadata {
    service: String,
    tenant: String,
    artifact: [u8; 32],
    authorization: [u8; 32],
    cpu_millis: u64,
    memory_bytes: u64,
}

/// Read a bounded isolated transcript and release only verified response
/// bytes.
#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    use galadril_execution_protocol::configuration::Record;
    let raw = std::env::var("GALADRIL_EXECUTION_METADATA")?;
    let metadata: Metadata = Record::Credential.decode(raw.as_bytes())?;
    ensure!(
        metadata.service == "scribe" &&
            (1..=128).contains(&metadata.tenant.len()) &&
            metadata.cpu_millis > 0 &&
            metadata.memory_bytes > 0,
        "Invalid resolver metadata"
    );
    ensure!(
        std::env::var("GALADRIL_EXECUTION_PERMIT")? ==
            "/run/credentials/permit.json",
        "Invalid permit location"
    );
    let permit = Permit::load(Path::new("/run/credentials/permit.json"))?;
    let key = Path::new("/run/credentials/caller-scribe");
    let mut input = Vec::new();
    std::io::stdin()
        .lock()
        .take(u64::try_from(MAX_FRAME)? + 1)
        .read_to_end(&mut input)?;
    ensure!(input.len() <= MAX_FRAME, "Oversized execution transcript");
    let demand = Demand {
        cpu_millis: metadata.cpu_millis,
        memory_bytes: metadata.memory_bytes,
        scratch_bytes: 0,
    };
    let grant = permit.bind(
        &metadata.service,
        &metadata.tenant,
        metadata.artifact,
        metadata.authorization,
        demand,
        &input,
    )?;
    let client = Client::connect(
        &configured_endpoint()?,
        &metadata.service,
        "sealed.v1",
        key,
    )
    .await?;
    let output = client.run(&metadata.tenant, grant, input).await?;
    ensure!(output.len() <= MAX_FRAME, "Oversized execution result");
    std::io::stdout().lock().write_all(&output)?;
    Ok(())
}
