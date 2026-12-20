//! Read one immutable version under a process-wide memory and concurrency cap.

use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use aws_sdk_s3::primitives::ByteStream;
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use galadril_execution_protocol::client::{Client, configured_endpoint};
use galadril_execution_protocol::digest;
use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;
use tokio::process::Command;
use tokio::sync::Semaphore;

use super::antivirus;
use crate::application::ports::upload_inspection::{
    InspectionScope, UploadInspection,
};
use crate::domain::upload::MAX_UPLOAD_BYTES;

static CHILDREN: Semaphore = Semaphore::const_new(2);
static SLOTS: Semaphore = Semaphore::const_new(2);

pub(crate) struct LocalControls;

async fn local(frame: Vec<u8>) -> Result<()> {
    let permit = CHILDREN.try_acquire()?;
    let (mut owner, reply) = tokio::sync::oneshot::channel();
    let task = tokio::spawn(async move {
        let mut worker = Command::new("/upload-inspector")
            .arg(std::process::id().to_string())
            .env_clear()
            .current_dir("/")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()?;
        let work = async {
            let mut input =
                worker.stdin.take().context("Inspection unavailable")?;
            input.write_all(&frame).await?;
            drop(input);
            ensure!(
                worker.wait().await?.success(),
                "Unsafe or unsupported file"
            );
            Ok::<_, anyhow::Error>(())
        };
        let result = tokio::select! {
            biased;
            ()=owner.closed()=>Err(anyhow::anyhow!("Cancelled")),
            result=work=>result,
        };
        if result.is_err() && worker.start_kill().is_err() {
            tracing::warn!(event.name = "upload.inspection.stop_failed");
        }
        if worker.wait().await.is_err() {
            permit.forget();
            anyhow::bail!("Unconfirmed inspector termination");
        }
        Ok::<_, anyhow::Error>(owner.send(result).is_ok())
    });
    let outcome = reply.await;
    ensure!(task.await??, "Inspection cancelled");
    outcome?
}

async fn parse(
    scope: InspectionScope<'_>,
    mime: &str,
    content: &[u8],
) -> Result<()> {
    ensure!(
        !scope.tenant.is_empty() &&
            !scope.actor.is_empty() &&
            !scope.object.is_empty(),
        "Missing inspection authority"
    );
    let frame = [mime.as_bytes(), &[0], content].concat();
    let Some(endpoint) = configured_endpoint()? else {
        return local(frame).await;
    };
    let client = Client::connect(
        &endpoint,
        "gateway",
        "verdict.v1",
        Path::new("/run/credentials/caller-gateway"),
    )
    .await?;
    let record = serde_json::to_vec(&(
        "inspect.v1",
        scope.tenant,
        scope.actor,
        scope.object,
        mime,
    ))?;
    let grant = crate::adapters::execution::delegate(
        crate::adapters::execution::Work::Inspect,
        scope.tenant,
        record,
        digest(&frame),
    )
    .await?;
    let output = client.run(scope.tenant, grant, frame).await?;
    ensure!(output.is_empty(), "Unexpected verdict payload");
    Ok(())
}

#[async_trait::async_trait]
impl UploadInspection for LocalControls {
    async fn verify(
        &self,
        scope: InspectionScope<'_>,
        mime: &str,
        content: &[u8],
    ) -> Result<()> {
        // Reject disallowed archive trees before invoking the antivirus
        // decoder.
        tokio::time::timeout(
            Duration::from_secs(10),
            parse(scope, mime, content),
        )
        .await??;
        tokio::time::timeout(
            Duration::from_secs(20),
            antivirus::scan(content),
        )
        .await??;
        Ok(())
    }
}

/// Inspect the exact, bounded package before handing it to Registry.
pub(crate) async fn inspect_package(
    scope: InspectionScope<'_>,
    content: &[u8],
) -> Result<()> {
    let _slot = tokio::time::timeout(Duration::from_secs(3), SLOTS.acquire())
        .await??;
    LocalControls
        .verify(scope, "application/vnd.galadril.plugin+zip", content)
        .await
}

async fn verify(
    controls: &dyn UploadInspection,
    scope: InspectionScope<'_>,
    mime: &str,
    size: i64,
    checksum: &str,
    mut body: ByteStream,
) -> Result<()> {
    ensure!((1..=MAX_UPLOAD_BYTES).contains(&size));
    ensure!(!mime.is_empty() && mime.len() <= 128 && !mime.contains('\0'));
    let expected = usize::try_from(size)?;
    let mut content = Vec::with_capacity(expected);
    let mut hash = Sha256::new();
    while let Some(chunk) = body.next().await {
        let chunk = chunk?;
        ensure!(
            chunk.len() <= expected - content.len(),
            "Upload exceeded declared length"
        );
        hash.update(&chunk);
        content.extend_from_slice(&chunk);
    }
    ensure!(
        expected == content.len() &&
            STANDARD.encode(hash.finalize()) == checksum,
        "Upload identity changed"
    );
    controls.verify(scope, mime, &content).await
}

/// Validate every byte of a staging version before issuing its conditional
/// copy.
///
/// # Errors
/// Returns a generic failure on identity mismatch, capacity exhaustion,
/// invalid format, malware, timeout, or loss of either mandatory control.
#[tracing::instrument(name = "upload.inspect", skip_all)]
pub(crate) async fn inspect(
    controls: &dyn UploadInspection,
    scope: InspectionScope<'_>,
    mime: &str,
    size: i64,
    checksum: &str,
    body: ByteStream,
) -> Result<()> {
    let _slot = tokio::time::timeout(Duration::from_secs(3), SLOTS.acquire())
        .await??;
    let verdict = tokio::time::timeout(
        Duration::from_secs(45),
        verify(controls, scope, mime, size, checksum, body),
    )
    .await;
    let clean = matches!(verdict, Ok(Ok(())));
    tracing::info!(event.name = "upload.inspection.completed", clean);
    ensure!(clean, "Quarantine verification failed");
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};

    use super::*;

    #[derive(Default)]
    struct Controls(AtomicUsize);

    #[async_trait::async_trait]
    impl UploadInspection for Controls {
        async fn verify(
            &self,
            _scope: InspectionScope<'_>,
            mime: &str,
            content: &[u8],
        ) -> Result<()> {
            self.0.fetch_add(1, Ordering::Relaxed);
            ensure!(mime == "text/plain" && content == b"proof");
            Ok(())
        }
    }

    #[tokio::test]
    async fn checksum_and_length_cover_the_full_stream_before_scan()
    -> Result<()> {
        let controls = Controls::default();
        let scope = InspectionScope {
            tenant: "tenant",
            actor: "actor",
            object: "object",
        };
        let fingerprint = STANDARD.encode(Sha256::digest(b"proof"));
        for size in [-1, 0, 4, 5, 6, MAX_UPLOAD_BYTES + 1] {
            let result = verify(
                &controls,
                scope,
                "text/plain",
                size,
                &fingerprint,
                ByteStream::from_static(b"proof"),
            )
            .await;
            assert_eq!(result.is_ok(), size == 5);
        }
        assert!(
            verify(
                &controls,
                scope,
                "text/plain",
                5,
                &fingerprint,
                ByteStream::from_static(b"other")
            )
            .await
            .is_err()
        );
        assert_eq!(controls.0.load(Ordering::Relaxed), 1);
        Ok(())
    }
}
