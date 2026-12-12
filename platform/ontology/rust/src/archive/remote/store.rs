//! Open active generations and coordinate bounded downloads between readers.

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use aws_sdk_s3::Client;
use futures::FutureExt;
use futures::future::{BoxFuture, Shared, WeakShared};
use tokio::time::Instant;

use super::cache::{Cache, Counters, Key};
use super::contract::Artifact;
use super::s3::S3;
use super::{
    Generation, ReadMetrics, RemoteArchive, RemoteError, RemoteOptions,
};
use crate::{Name, QualifiedName};

/// A private, tenant-scoped RustFS/S3 namespace owned by the backend.
///
/// # Examples
///
/// The service selects its namespace and retains storage credentials. The
/// returned snapshot is bound to the active manifest's generation.
///
/// ```no_run
/// use galadril_ontology::archive::remote::{
///     Generation, RemoteOptions, RemoteStore,
/// };
///
/// # async fn example(client: aws_sdk_s3::Client)
/// #     -> Result<Generation, Box<dyn std::error::Error>> {
/// let store = RemoteStore::connect(
///     client,
///     "ontology-artifacts",
///     "acme".parse()?,
///     "communication.mail".parse()?,
///     RemoteOptions::default(),
/// )
/// .await?;
/// let snapshot = store.open().await?;
/// # Ok(snapshot.generation())
/// # }
/// ```
#[derive(Clone)]
pub struct RemoteStore {
    pub(super) storage: S3,
    pub(super) tenant: Box<str>,
    pub(super) options: RemoteOptions,
    pub(super) cache: Arc<Cache>,
    pub(super) counters: Arc<Counters>,
    pub(super) range_flights: Arc<RangeFlights>,
}

impl RemoteStore {
    /// Validates an unversioned bucket and probes conditional writes using
    /// isolated temporary keys before enabling publication or cleanup.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid configuration, unsupported versioning
    /// or conditional writes, or a failed or timed-out storage probe.
    pub async fn connect(
        client: Client,
        bucket: &str,
        tenant: Name,
        project: QualifiedName,
        options: RemoteOptions,
    ) -> Result<Self, RemoteError> {
        Self::connect_namespace(
            client,
            bucket,
            tenant.as_str(),
            tenant.clone(),
            project,
            options,
        )
        .await
    }

    /// Separates authenticated tenant identity from its safe storage segment.
    ///
    /// The host owns namespace selection. Hashing an IAM tenant must never
    /// rewrite the identity checked by the archive's authorization boundary.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Configuration`] for an empty bucket, invalid
    /// logical tenant identity, or invalid limits. Bucket validation and
    /// the conditional-write probe can return storage or integrity errors.
    pub async fn connect_namespace(
        client: Client,
        bucket: &str,
        logical_tenant: &str,
        namespace: Name,
        project: QualifiedName,
        options: RemoteOptions,
    ) -> Result<Self, RemoteError> {
        options.validate()?;
        if bucket.is_empty() ||
            logical_tenant.is_empty() ||
            logical_tenant.len() > 64 ||
            !logical_tenant.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
            })
        {
            return Err(RemoteError::Configuration);
        }
        let prefix = format!("gol/v1/{namespace}/{project}/");
        let storage = S3::new(client, bucket, prefix, options.timeout);
        storage.ensure_unversioned().await?;
        storage.probe().await?;
        let cache =
            Arc::new(Cache::new(options.ram_bytes, options.disk.clone()));
        Ok(Self {
            storage,
            tenant: logical_tenant.into(),
            options,
            cache,
            counters: Arc::default(),
            range_flights: Arc::default(),
        })
    }

    /// Reads the current generation for use as an expected publication value.
    /// An absent or deactivated manifest yields `None`.
    ///
    /// # Errors
    ///
    /// Returns an error if storage cannot read the manifest, its timing
    /// profile differs from this store's, or its contents are invalid.
    pub async fn active(&self) -> Result<Option<Generation>, RemoteError> {
        Ok(self.load().await?.state.active.map(|artifact| artifact.id))
    }

    /// Opens the current archive under a single bounded generation snapshot.
    ///
    /// # Errors
    ///
    /// Returns an error if there is no active generation, the manifest or
    /// pinned artifact cannot be read or verified, or the reader window
    /// elapses during opening.
    pub async fn open(&self) -> Result<RemoteArchive, RemoteError> {
        self.open_selected(None).await
    }

    /// Opens an exact active generation without renewing retired retention.
    ///
    /// Existing handles retain their original bounded lease across activation.
    /// A new request cannot prolong a retired generation's cleanup deadline.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Conflict`] if another generation is active or
    /// [`RemoteError::Missing`] if none is active. The storage, integrity,
    /// and lifetime errors of [`Self::open`] also apply.
    pub async fn open_generation(
        &self,
        generation: Generation,
    ) -> Result<RemoteArchive, RemoteError> {
        self.open_selected(Some(generation)).await
    }

    async fn open_selected(
        &self,
        expected: Option<Generation>,
    ) -> Result<RemoteArchive, RemoteError> {
        let lifetime = Window::new(self.options.reader_window);
        let open = async {
            let artifact = self
                .load()
                .await?
                .state
                .active
                .ok_or(RemoteError::Missing)?;
            let generation = artifact.id;
            if expected.is_some_and(|expected| expected != generation) {
                return Err(RemoteError::Conflict);
            }
            RemoteArchive::open(self, artifact, lifetime).await
        };
        within(lifetime, open).await
    }

    /// Returns cumulative cache and network counters for this store.
    #[must_use]
    pub fn metrics(&self) -> ReadMetrics {
        self.counters.read()
    }
}

type RangeRead = BoxFuture<'static, Result<Arc<[u8]>, RemoteError>>;
type RangeDownload = Shared<RangeRead>;
type RangeIdentity = (Key, u64, Box<str>);

const MAX_TRACKED_RANGE_DOWNLOADS: usize = 64;

#[derive(Default)]
pub(super) struct RangeFlights(
    Mutex<BTreeMap<RangeIdentity, WeakShared<RangeRead>>>,
);

impl RangeFlights {
    pub(super) fn join(
        &self,
        key: Key,
        artifact: &Artifact,
        read: impl FnOnce() -> RangeRead,
    ) -> RangeDownload {
        let Ok(mut downloads) = self.0.lock() else {
            tracing::debug!(event.name = "gol.remote.range_join_unavailable");
            return read().shared();
        };
        let id = (key, artifact.bytes, artifact.etag.clone());
        if let Some(download) =
            downloads.get(&id).and_then(WeakShared::upgrade) &&
            !download.peek().is_some_and(Result::is_err)
        {
            return download;
        }

        if downloads.len() == MAX_TRACKED_RANGE_DOWNLOADS {
            downloads.retain(|_, download| download.upgrade().is_some());
        }
        let download = read().shared();
        // Only readers own the polling future. Dropping the last reader
        // cancels the GET, including when its snapshot window expires.
        if (downloads.len() < MAX_TRACKED_RANGE_DOWNLOADS ||
            downloads.contains_key(&id)) &&
            let Some(weak) = download.downgrade()
        {
            downloads.insert(id, weak);
        }
        download
    }
}

#[derive(Clone, Copy)]
pub(super) struct Window {
    deadline: Instant,
    wall_start: SystemTime,
    duration: Duration,
}

impl Window {
    pub(super) fn new(duration: Duration) -> Self {
        Self {
            deadline: Instant::now() + duration,
            wall_start: SystemTime::now(),
            duration,
        }
    }

    pub(super) fn live(self) -> bool {
        Instant::now() < self.deadline &&
            self.wall_start
                .elapsed()
                .is_ok_and(|elapsed| elapsed < self.duration)
    }
}

pub(super) async fn within<T>(
    window: Window,
    request: impl Future<Output = Result<T, RemoteError>>,
) -> Result<T, RemoteError> {
    if !window.live() {
        return Err(RemoteError::Expired);
    }
    let result = tokio::time::timeout_at(window.deadline, request)
        .await
        .map_err(|_| RemoteError::Expired)?;
    if !window.live() {
        return Err(RemoteError::Expired);
    }
    result
}

#[cfg(test)]
#[path = "../../../tests/support/remote/range_flights.rs"]
mod range_flight_tests;
