//! Object-store boundary contracts against the pinned RustFS fixture.

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use anyhow::{Context, Result, anyhow};
use aws_sdk_s3::Client;
use aws_sdk_s3::config::interceptors::BeforeTransmitInterceptorContextRef;
use aws_sdk_s3::config::{ConfigBag, Intercept, RuntimeComponents};
use aws_sdk_s3::error::BoxError;
use aws_sdk_s3::primitives::ByteStream;
use aws_sdk_s3::types::{BucketVersioningStatus, VersioningConfiguration};
use document_compiler::adapters::objects::S3Objects;
use document_compiler::ports::ObjectStore;
use galadril_document_compiler::domain::MAX_PDF_BYTES;

#[path = "../../../platform/ontology/rust/tests/support/rustfs.rs"]
mod rustfs;

#[derive(Clone, Debug, Default)]
struct RequestCount(Arc<AtomicUsize>);

impl RequestCount {
    fn total(&self) -> usize {
        self.0.load(Ordering::Relaxed)
    }
}

impl Intercept for RequestCount {
    fn name(&self) -> &'static str {
        "CompilerArtifactRequestCount"
    }

    fn read_before_transmit(
        &self,
        _context: &BeforeTransmitInterceptorContextRef<'_>,
        _runtime_components: &RuntimeComponents,
        _config: &mut ConfigBag,
    ) -> Result<(), BoxError> {
        self.0.fetch_add(1, Ordering::Relaxed);
        Ok(())
    }
}

#[tokio::test]
async fn bounded_reads_and_conditional_writes_preserve_artifact_bytes()
-> Result<()> {
    let fixture = rustfs::start().await.map_err(|error| anyhow!("{error}"))?;
    let objects =
        S3Objects::new(fixture.client.clone(), rustfs::BUCKET.into())?;
    objects.probe().await?;
    let key = "tenant-a/jobs/conditional";
    let left = vec![0x4f; 256 * 1024];
    let right = vec![0x7f; 256 * 1024];
    let (left_result, right_result) = tokio::join!(
        objects.put_new(key, left.clone()),
        objects.put_new(key, right.clone()),
    );
    match (left_result.is_ok(), right_result.is_ok()) {
        (true, false) => assert_eq!(objects.get(key, left.len()).await?, left),
        (false, true) => {
            assert_eq!(objects.get(key, right.len()).await?, right)
        },
        _ => anyhow::bail!("Exactly one conditional write should commit"),
    }

    let stored = objects.get(key, usize::MAX).await?;
    objects.put_new(key, stored.clone()).await?;
    assert!(objects.get(key, stored.len() - 1).await.is_err());
    let other = if stored == left { right } else { left };
    assert!(objects.put_new(key, other).await.is_err());
    assert_eq!(objects.get(key, stored.len()).await?, stored);

    let unbounded = "tenant-a/jobs/oversize";
    fixture
        .client
        .put_object()
        .bucket(rustfs::BUCKET)
        .key(unbounded)
        .body(ByteStream::from(vec![0x4f; MAX_PDF_BYTES + 1]))
        .send()
        .await?;
    assert!(objects.get(unbounded, usize::MAX).await.is_err());
    assert!(
        objects
            .put_new("tenant-a/jobs/write-limit", vec![0; MAX_PDF_BYTES + 1])
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn artifact_purge_batches_versions_and_leaves_prefix_neighbors_intact()
-> Result<()> {
    let fixture = rustfs::start().await.map_err(|error| anyhow!("{error}"))?;
    let requests = RequestCount::default();
    let client = Client::from_conf(
        fixture
            .client
            .config()
            .to_builder()
            .interceptor(requests.clone())
            .build(),
    );
    client
        .put_bucket_versioning()
        .bucket(rustfs::BUCKET)
        .versioning_configuration(
            VersioningConfiguration::builder()
                .status(BucketVersioningStatus::Enabled)
                .build(),
        )
        .send()
        .await?;
    let objects = S3Objects::new(client.clone(), rustfs::BUCKET.into())?;
    let key = "tenant-a/jobs/document";
    for version in 0..32_u8 {
        client
            .put_object()
            .bucket(rustfs::BUCKET)
            .key(key)
            .body(ByteStream::from(vec![version]))
            .send()
            .await?;
    }
    let sibling = "tenant-a/jobs/document-backup";
    let other_tenant = "tenant-b/jobs/document";
    for neighbor in [sibling, other_tenant] {
        objects.put_new(neighbor, vec![5]).await?;
    }
    let initial = client
        .list_object_versions()
        .bucket(rustfs::BUCKET)
        .prefix(key)
        .send()
        .await?;
    assert_eq!(
        initial
            .versions()
            .iter()
            .filter(|version| version.key() == Some(key))
            .count(),
        32
    );
    let start = Instant::now();
    let before = requests.total();
    objects.delete(key).await?;
    let calls = requests.total() - before;
    println!(
        "artifact_versions=32 requests={calls} elapsed_us={}",
        start.elapsed().as_micros()
    );

    let remainder = client
        .list_object_versions()
        .bucket(rustfs::BUCKET)
        .prefix(key)
        .send()
        .await?;
    assert!(
        remainder
            .versions()
            .iter()
            .all(|version| version.key() != Some(key))
    );
    assert!(
        remainder
            .delete_markers()
            .iter()
            .all(|marker| marker.key() != Some(key))
    );
    assert!(!objects.exists(key).await?);
    assert_eq!(objects.get(sibling, 1).await?, [5]);
    assert_eq!(objects.get(other_tenant, 1).await?, [5]);
    objects
        .delete(key)
        .await
        .context("purge replay should succeed")?;
    assert_eq!(calls, 4, "logical delete, listing and two version batches");
    Ok(())
}
