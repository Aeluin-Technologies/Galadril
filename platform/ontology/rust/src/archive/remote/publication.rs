//! The live manifest serializes activation and retirement across processes.

use std::collections::BTreeMap;
use std::sync::atomic::Ordering::Relaxed;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::time::Instant;

#[cfg(feature = "parser")]
use super::PublicationProvenance;
use super::contract::Artifact;
use super::s3::Condition;
#[cfg(feature = "parser")]
use super::store::{Window, within};
use super::{Generation, RemoteError, RemoteOptions, RemoteStore};

const MANIFEST: &str = "manifest.json";
const MANIFEST_BYTES: usize = 64 * 1024;
const MAX_PENDING: usize = 256;
const CAS_TRIES: usize = 16;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Manifest {
    version: u32,
    reader_ms: u64,
    publisher_ms: u64,
    // Every CAS needs a fresh ETag, including when an interleaving restores
    // the previous semantic state.
    revision: Generation,
    // Deactivation fences staged writers even when active was already None.
    fence: Generation,
    pub active: Option<Artifact>,
    pending: BTreeMap<Generation, Status>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
enum Status {
    Staging,
    Retired,
    Deleting,
}

pub(super) struct Current {
    pub state: Manifest,
    etag: Option<Box<str>>,
}

/// An uploaded generation awaiting activation.
///
/// Dropping this token leaves the active manifest intact. The reaper can
/// reclaim the staged object after the publication window.
#[cfg(feature = "parser")]
pub struct Staged {
    store: RemoteStore,
    artifact: Artifact,
    expected: Option<Generation>,
    fence: Generation,
    lifetime: Window,
}

/// A local observation that must span a complete retirement interval.
///
/// A restarted worker can observe the same entries and begin a new interval.
/// Object keys are never reused.
pub struct Cleanup {
    store: RemoteStore,
    observed: Instant,
    candidates: BTreeMap<Generation, Status>,
}

impl Manifest {
    fn new(options: &RemoteOptions) -> Result<Self, RemoteError> {
        Ok(Self {
            version: 2,
            reader_ms: u64::try_from(options.reader_window.as_millis())
                .map_err(|_| RemoteError::Configuration)?,
            publisher_ms: u64::try_from(
                options.publication_window.as_millis(),
            )
            .map_err(|_| RemoteError::Configuration)?,
            revision: Generation::new(),
            fence: Generation::new(),
            active: None,
            pending: BTreeMap::new(),
        })
    }

    fn validate(&self, options: &RemoteOptions) -> Result<(), RemoteError> {
        if self.version != 2 ||
            u128::from(self.reader_ms) != options.reader_window.as_millis() ||
            u128::from(self.publisher_ms) !=
                options.publication_window.as_millis()
        {
            return Err(RemoteError::Configuration);
        }
        if self.pending.len() > MAX_PENDING ||
            self.active.as_ref().is_some_and(|artifact| {
                self.pending.contains_key(&artifact.id) ||
                    artifact.etag.is_empty() ||
                    artifact.bytes <
                        crate::archive::container::HEADER_LEN as u64 ||
                    artifact
                        .provenance
                        .as_ref()
                        .is_some_and(|provenance| !provenance.valid())
            })
        {
            return Err(RemoteError::Integrity);
        }
        Ok(())
    }
}

impl RemoteStore {
    pub(super) async fn load(&self) -> Result<Current, RemoteError> {
        self.counters.manifest_requests.fetch_add(1, Relaxed);
        match self.storage.get(MANIFEST, MANIFEST_BYTES).await? {
            Some((bytes, etag)) => {
                self.counters
                    .manifest_bytes
                    .fetch_add(bytes.len() as u64, Relaxed);
                let state: Manifest = super::super::decode(&bytes)
                    .map_err(|_| RemoteError::Integrity)?;
                state.validate(&self.options)?;
                Ok(Current {
                    state,
                    etag: Some(etag),
                })
            },
            None => Ok(Current {
                state: Manifest::new(&self.options)?,
                etag: None,
            }),
        }
    }

    async fn commit(&self, current: &mut Current) -> Result<(), RemoteError> {
        current.state.revision = Generation::new();
        let payload = serde_json::to_vec(&current.state)
            .map_err(|_| RemoteError::Integrity)?;
        if payload.len() > MANIFEST_BYTES {
            return Err(RemoteError::Capacity);
        }
        let when = current
            .etag
            .as_deref()
            .map_or(Condition::Create, Condition::Matches);
        self.storage.put(MANIFEST, payload, when).await?;
        Ok(())
    }

    #[cfg(feature = "parser")]
    async fn reserve(
        &self,
        expected: Option<Generation>,
        id: Generation,
    ) -> Result<Generation, RemoteError> {
        for _ in 0..CAS_TRIES {
            let mut current = self.load().await?;
            if current.state.active.as_ref().map(|artifact| artifact.id) !=
                expected ||
                current.state.pending.contains_key(&id)
            {
                return Err(RemoteError::Conflict);
            }
            if current.state.pending.len() == MAX_PENDING {
                return Err(RemoteError::Capacity);
            }
            current.state.pending.insert(id, Status::Staging);
            let fence = current.state.fence;
            match self.commit(&mut current).await {
                Err(RemoteError::Conflict) => continue,
                Ok(()) => return Ok(fence),
                Err(error) => return Err(error),
            }
        }
        Err(RemoteError::Conflict)
    }

    /// Uploads and verifies the archive after reserving its generation.
    /// Activation checks the expected generation again.
    ///
    /// # Errors
    ///
    /// Returns an error if the active generation differs from `expected`,
    /// the reservation cannot be committed, publication capacity is exhausted,
    /// the publication window elapses, or storage rejects or fails to verify
    /// the upload. A failed stage can leave a reservation for deferred
    /// cleanup.
    #[cfg(feature = "parser")]
    pub async fn stage(
        &self,
        archive: &super::super::CompiledArchive,
        expected: Option<Generation>,
    ) -> Result<Staged, RemoteError> {
        self.stage_inner(archive, expected, None).await
    }

    /// Reserves, uploads, and verifies an artifact with atomic host
    /// provenance.
    ///
    /// Registry rechecks source existence after staging and before activation
    /// so a concurrent source deletion cannot revive a removed ontology.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Configuration`] if the provenance is invalid
    /// or its module versions differ from those in the compiled archive.
    /// The reservation, upload, and lifetime errors of [`Self::stage`] also
    /// apply.
    #[cfg(feature = "parser")]
    pub async fn stage_with_provenance(
        &self,
        archive: &super::super::CompiledArchive,
        expected: Option<Generation>,
        provenance: PublicationProvenance,
    ) -> Result<Staged, RemoteError> {
        if !provenance.valid() ||
            provenance.modules != archive.versions().ontologies
        {
            return Err(RemoteError::Configuration);
        }
        self.stage_inner(archive, expected, Some(provenance)).await
    }

    #[cfg(feature = "parser")]
    async fn stage_inner(
        &self,
        archive: &super::super::CompiledArchive,
        expected: Option<Generation>,
        provenance: Option<PublicationProvenance>,
    ) -> Result<Staged, RemoteError> {
        let lifetime = Window::new(self.options.publication_window);
        within(lifetime, async {
            self.storage.ensure_unversioned().await?;
            let id = Generation::new();
            let fence = self.reserve(expected, id).await?;
            let bytes = archive.bytes();
            let key = artifact_key(id);
            let etag = self
                .storage
                .put(&key, bytes.to_vec(), Condition::Create)
                .await?;
            self.storage.verify(&key, bytes, &etag).await?;
            tracing::debug!(
                event.name = "gol.remote.stage_verified",
                byte_count = bytes.len()
            );
            Ok(Staged {
                store: self.clone(),
                artifact: Artifact {
                    id,
                    pin: archive.pin().0,
                    bytes: bytes.len() as u64,
                    etag,
                    provenance,
                },
                expected,
                fence,
                lifetime,
            })
        })
        .await
    }

    /// Publishes a checked artifact through the staged protocol.
    ///
    /// # Errors
    ///
    /// Propagates staging and activation failures, including a changed active
    /// generation, a fenced reservation, a full manifest, an expired window,
    /// or a storage or integrity failure.
    #[cfg(feature = "parser")]
    pub async fn publish(
        &self,
        archive: &super::super::CompiledArchive,
        expected: Option<Generation>,
    ) -> Result<Generation, RemoteError> {
        self.stage(archive, expected).await?.activate().await
    }

    /// Activates provenance and bytes through the same manifest CAS.
    ///
    /// # Errors
    ///
    /// Propagates invalid provenance and staging errors from
    /// [`Self::stage_with_provenance`] and activation errors from
    /// [`Staged::activate`].
    #[cfg(feature = "parser")]
    pub async fn publish_with_provenance(
        &self,
        archive: &super::super::CompiledArchive,
        expected: Option<Generation>,
        provenance: PublicationProvenance,
    ) -> Result<Generation, RemoteError> {
        self.stage_with_provenance(archive, expected, provenance)
            .await?
            .activate()
            .await
    }

    /// Deactivates the selected generation and fences all earlier staging.
    ///
    /// Fencing an empty manifest is intentional: a pending initial publisher
    /// must not resurrect a source removed before its first activation.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Conflict`] if `expected` no longer matches or
    /// the manifest cannot be updated after bounded retries. Returns an
    /// error if there is no capacity to retain the active artifact as retired
    /// or the manifest cannot be read, validated, or written.
    pub async fn deactivate(
        &self,
        expected: Option<Generation>,
    ) -> Result<(), RemoteError> {
        self.storage.ensure_unversioned().await?;
        for _ in 0..CAS_TRIES {
            let mut current = self.load().await?;
            if current.state.active.as_ref().map(|artifact| artifact.id) !=
                expected
            {
                return Err(RemoteError::Conflict);
            }
            if current.state.active.is_some() &&
                current.state.pending.len() == MAX_PENDING
            {
                return Err(RemoteError::Capacity);
            }
            current.state.fence = Generation::new();
            if let Some(active) = current.state.active.take() {
                current.state.pending.insert(active.id, Status::Retired);
            }
            match self.commit(&mut current).await {
                Ok(()) => {
                    tracing::info!(event.name = "gol.remote.deactivated");
                    return Ok(());
                },
                Err(RemoteError::Conflict) => continue,
                Err(error) => return Err(error),
            }
        }
        Err(RemoteError::Conflict)
    }

    /// Retires an exact active generation while preserving existing leases.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Conflict`] if `expected` is no longer active.
    /// The capacity, manifest, and storage errors of [`Self::deactivate`]
    /// also apply.
    pub async fn retire(
        &self,
        expected: Generation,
    ) -> Result<(), RemoteError> {
        self.deactivate(Some(expected)).await
    }

    /// Starts observing candidates for deferred cleanup.
    ///
    /// # Errors
    ///
    /// Returns an error if the current manifest cannot be read or verified
    /// against this store's timing profile and integrity constraints.
    pub async fn observe_cleanup(&self) -> Result<Cleanup, RemoteError> {
        let current = self.load().await?;
        Ok(Cleanup {
            store: self.clone(),
            observed: Instant::now(),
            candidates: current.state.pending,
        })
    }

    async fn mark_deleting(
        &self,
        id: Generation,
        expected: Status,
    ) -> Result<bool, RemoteError> {
        for _ in 0..CAS_TRIES {
            let mut current = self.load().await?;
            match current.state.pending.get(&id) {
                Some(Status::Deleting) => return Ok(true),
                Some(status) if *status == expected => {},
                _ => return Ok(false),
            }
            current.state.pending.insert(id, Status::Deleting);
            match self.commit(&mut current).await {
                Ok(()) => return Ok(true),
                Err(RemoteError::Conflict) => continue,
                Err(error) => return Err(error),
            }
        }
        Err(RemoteError::Conflict)
    }

    async fn forget(&self, id: Generation) -> Result<(), RemoteError> {
        for _ in 0..CAS_TRIES {
            let mut current = self.load().await?;
            if current.state.pending.get(&id) != Some(&Status::Deleting) {
                return Ok(());
            }
            current.state.pending.remove(&id);
            match self.commit(&mut current).await {
                Err(RemoteError::Conflict) => continue,
                result => return result,
            }
        }
        Err(RemoteError::Conflict)
    }
}

#[cfg(feature = "parser")]
impl Staged {
    /// Borrows the private catalog before trusted preactivation provisioning.
    #[must_use]
    pub fn provenance(&self) -> Option<&PublicationProvenance> {
        self.artifact.provenance.as_ref()
    }

    /// Switches the operational manifest by compare-and-swap.
    /// An existing active generation becomes retired and stays available
    /// to readers holding its original lease.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Conflict`] if the expected active generation,
    /// fence, or staging reservation has changed, or retries are exhausted.
    /// The original publication window bounds activation. Expiry, storage
    /// errors, or an invalid manifest can also prevent the switch.
    pub async fn activate(self) -> Result<Generation, RemoteError> {
        let id = self.artifact.id;
        within(self.lifetime, async {
            self.store.storage.ensure_unversioned().await?;
            for _ in 0..CAS_TRIES {
                let mut current = self.store.load().await?;
                if current.state.active.as_ref().map(|artifact| artifact.id) !=
                    self.expected ||
                    current.state.fence != self.fence ||
                    current.state.pending.get(&id) != Some(&Status::Staging)
                {
                    return Err(RemoteError::Conflict);
                }
                current.state.pending.remove(&id);
                if let Some(previous) =
                    current.state.active.replace(self.artifact.clone())
                {
                    current.state.pending.insert(previous.id, Status::Retired);
                }
                match self.store.commit(&mut current).await {
                    Ok(()) => {
                        tracing::info!(event.name = "gol.remote.activated");
                        return Ok(id);
                    },
                    Err(RemoteError::Conflict) => continue,
                    Err(error) => return Err(error),
                }
            }
            Err(RemoteError::Conflict)
        })
        .await
    }
}

impl Cleanup {
    /// Reclaims candidates whose observation covers their complete use
    /// window, including generations fenced by an interrupted sweep.
    /// Earlier deletions remain committed if a later cleanup step fails.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Retained`] if candidates still need to age and
    /// nothing was removed. Returns an error if manifest fencing, storage
    /// deletion, or verification of orphan candidates fails.
    pub async fn sweep(&self) -> Result<usize, RemoteError> {
        self.store.storage.ensure_unversioned().await?;
        let (observed_removals, retained) =
            self.reap_observed_generations().await?;
        let removed = observed_removals + self.reap_orphaned_uploads().await?;
        tracing::debug!(event.name = "gol.remote.cleanup", removed, retained);
        if removed == 0 && retained {
            return Err(RemoteError::Retained);
        }
        Ok(removed)
    }

    async fn reap_observed_generations(
        &self,
    ) -> Result<(usize, bool), RemoteError> {
        let mut removed = 0;
        let mut retained = false;
        for (id, status) in &self.candidates {
            let grace = match status {
                Status::Staging => self.store.options.publication_window * 2,
                Status::Retired => self.store.options.reader_window * 2,
                Status::Deleting => Duration::ZERO,
            };
            if self.observed.elapsed() < grace {
                retained = true;
                continue;
            }
            if self.store.mark_deleting(*id, *status).await? {
                self.store.storage.delete(&artifact_key(*id)).await?;
                self.store.forget(*id).await?;
                removed += 1;
            }
        }
        Ok((removed, retained))
    }

    async fn reap_orphaned_uploads(&self) -> Result<usize, RemoteError> {
        let artifacts = self.store.storage.list_artifacts().await?;
        if artifacts.is_empty() {
            return Ok(0);
        }

        // A timed-out PUT can arrive after cleanup forgets its reservation.
        // Every upload follows reservation, and generation keys are never
        // reused. One manifest read after the complete listing therefore
        // protects each artifact that can still be active or staged.
        let current = self.store.load().await?;
        if current.etag.is_none() {
            return Ok(0);
        }
        let active = current.state.active.as_ref().map(|artifact| artifact.id);

        let mut removed = 0;
        for (key, id) in artifacts {
            if active != Some(id) && !current.state.pending.contains_key(&id) {
                self.store.storage.delete(&key).await?;
                removed += 1;
            }
        }
        Ok(removed)
    }
}

pub(super) fn artifact_key(id: Generation) -> String {
    format!("artifacts/{id}.golc")
}
