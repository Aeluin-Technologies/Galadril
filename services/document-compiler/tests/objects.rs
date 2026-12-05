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
use aws_sdk_s3::types::{
    BucketVersioningStatus, ObjectLockLegalHold, ObjectLockLegalHoldStatus,
    VersioningConfiguration,
};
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
    let _container = fixture.container;
    let objects = S3Objects::new(
        rustfs::client(&fixture.endpoint),
        rustfs::BUCKET.into(),
    )?;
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

    let empty = "tenant-a/jobs/empty";
    objects.put_new(empty, Vec::new()).await?;
    objects.put_new(empty, Vec::new()).await?;
    assert!(objects.get(empty, 0).await?.is_empty());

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
    let keys = rustfs::object_keys(&fixture.client)
        .await
        .map_err(|error| anyhow!("{error}"))?;
    assert_eq!(keys, [key, empty, unbounded]);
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
    let (keys, cursor) = objects.list("tenant-a/jobs/", "").await?;
    assert_eq!(keys, [sibling]);
    assert!(cursor.is_empty());
    let (keys, cursor) = objects.list("tenant-a/jobs/", sibling).await?;
    assert!(keys.is_empty() && cursor.is_empty());
    assert!(objects.list("tenant-a/jobs/", other_tenant).await.is_err());
    objects
        .delete(key)
        .await
        .context("purge replay should succeed")?;
    assert_eq!(
        calls, 4,
        "logical delete, listing, data batch and marker delete"
    );
    Ok(())
}

#[tokio::test]
async fn partial_purge_preserves_the_marker_until_a_retry_clears_all_versions()
-> Result<()> {
    let fixture = rustfs::start().await.map_err(|error| anyhow!("{error}"))?;
    let client = &fixture.client;
    let bucket = "locked-compiler-artifacts";
    let key = "tenant-a/jobs/document";
    client
        .create_bucket()
        .bucket(bucket)
        .object_lock_enabled_for_bucket(true)
        .send()
        .await?;
    let protected = client
        .put_object()
        .bucket(bucket)
        .key(key)
        .body(ByteStream::from_static(b"protected"))
        .send()
        .await?;
    let version = protected
        .version_id()
        .context("S3 did not give the artifact a version")?;
    client
        .put_object_legal_hold()
        .bucket(bucket)
        .key(key)
        .version_id(version)
        .legal_hold(
            ObjectLockLegalHold::builder()
                .status(ObjectLockLegalHoldStatus::On)
                .build(),
        )
        .send()
        .await?;
    client
        .put_object()
        .bucket(bucket)
        .key(key)
        .body(ByteStream::from_static(b"unprotected"))
        .send()
        .await?;

    let objects = S3Objects::new(client.clone(), bucket.into())?;
    let error = objects
        .delete(key)
        .await
        .err()
        .context("S3 should refuse a held version")?;
    assert_eq!(error.to_string(), "Artifact version purge failed");
    assert!(!objects.exists(key).await?);
    let interrupted = client
        .list_object_versions()
        .bucket(bucket)
        .prefix(key)
        .send()
        .await?;
    assert_eq!(
        interrupted
            .versions()
            .iter()
            .filter_map(|version| version.version_id())
            .collect::<Vec<_>>(),
        [version]
    );
    assert!(
        interrupted
            .delete_markers()
            .iter()
            .any(|marker| marker.is_latest() == Some(true))
    );

    client
        .put_object_legal_hold()
        .bucket(bucket)
        .key(key)
        .version_id(version)
        .legal_hold(
            ObjectLockLegalHold::builder()
                .status(ObjectLockLegalHoldStatus::Off)
                .build(),
        )
        .send()
        .await?;
    objects.delete(key).await?;
    let cleared = client
        .list_object_versions()
        .bucket(bucket)
        .prefix(key)
        .send()
        .await?;
    assert!(cleared.versions().is_empty());
    assert!(cleared.delete_markers().is_empty());
    Ok(())
}
