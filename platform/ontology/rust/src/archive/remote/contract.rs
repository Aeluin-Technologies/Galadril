//! Remote storage limits, generation identity and publication provenance.

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use std::str::FromStr;
use std::time::Duration;
use std::{fmt, io};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::{ModuleVersion, OntologyId, SymbolRef};

/// Storage and resource bounds shared by the trusted backend.
#[derive(Clone, Debug)]
pub struct RemoteOptions {
    /// Maximum lifetime of a generation held by a reader.
    pub reader_window: Duration,
    /// Maximum total staging and activation lifetime, including upload.
    pub publication_window: Duration,
    /// Deadline for one storage operation, including its response body.
    pub timeout: Duration,
    /// Maximum aggregate size of the memory cache.
    pub ram_bytes: usize,
    /// Optional backend-only directory for anonymous SSD cache files.
    pub disk: Option<DiskCache>,
    /// Maximum number of independent index paths per batch (1–8).
    pub parallelism: usize,
}

impl Default for RemoteOptions {
    fn default() -> Self {
        Self {
            reader_window: Duration::from_secs(30),
            publication_window: Duration::from_secs(300),
            timeout: Duration::from_secs(5),
            ram_bytes: 16 * 1024 * 1024,
            disk: None,
            parallelism: 1,
        }
    }
}

impl RemoteOptions {
    /// Validates the timing, space, and concurrency limits before connecting.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteError::Configuration`] if a duration is outside one
    /// millisecond to one hour or has sub-millisecond precision, parallelism
    /// is outside `1..=8`, or an enabled disk cache has no capacity.
    pub fn validate(&self) -> Result<(), RemoteError> {
        let valid_window = |window: Duration| {
            (Duration::from_millis(1)..=Duration::from_secs(3_600))
                .contains(&window) &&
                window == Duration::from_millis(window.as_millis() as u64)
        };
        if !valid_window(self.reader_window) ||
            !valid_window(self.publication_window) ||
            !valid_window(self.timeout) ||
            !matches!(self.parallelism, 1..=8) ||
            self.disk.as_ref().is_some_and(|disk| disk.bytes == 0)
        {
            return Err(RemoteError::Configuration);
        }
        Ok(())
    }
}

/// Space bound for anonymous temporary cache files.
#[derive(Clone, Debug)]
pub struct DiskCache {
    /// Local SSD directory accessible only to the backend.
    pub directory: PathBuf,
    /// Maximum aggregate content size.
    pub bytes: usize,
}

/// A globally unique generation within the trusted storage namespace.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Generation(pub(super) Uuid);

impl Generation {
    pub(super) fn new() -> Self {
        Self(Uuid::new_v4())
    }
}

impl fmt::Display for Generation {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.simple().fmt(f)
    }
}

impl FromStr for Generation {
    type Err = RemoteError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        if value.len() != 32 ||
            !value.bytes().all(|byte| {
                byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
            })
        {
            return Err(RemoteError::Configuration);
        }
        Uuid::parse_str(value)
            .map(Self)
            .map_err(|_| RemoteError::Configuration)
    }
}

/// Private compilation provenance activated with the matching artifact.
///
/// Candidate names are inputs to authorization, never a public discovery
/// result. Only the gate's authorized descriptions may leave the backend.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PublicationProvenance {
    /// Immutable source commit selected by the publishing Registry.
    pub source_revision: Box<str>,
    /// Exact imported generations used by the compiler.
    pub dependencies: BTreeMap<OntologyId, Generation>,
    /// Logical candidate symbols belonging to the published source package.
    pub candidates: Vec<SymbolRef>,
    /// Exact module versions contained in the archive.
    pub modules: BTreeSet<ModuleVersion>,
}

impl PublicationProvenance {
    pub(super) fn valid(&self) -> bool {
        !self.source_revision.is_empty() &&
            self.source_revision.len() <= 256 &&
            self.source_revision.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
            }) &&
            self.dependencies.len() <= 256 &&
            self.modules.len() <= 256 &&
            self.candidates.len() <= 4096 &&
            self.candidates.iter().all(|symbol| {
                self.modules.iter().any(|module| {
                    module.ontology() == symbol.key().ontology() &&
                        module.version() == symbol.version()
                })
            }) &&
            self.candidates.windows(2).all(|pair| match pair {
                [left, right] => left < right,
                _ => false,
            })
    }
}

/// Backend-only storage failure categories. Query methods collapse errors
/// to the same unavailable result as a denied disclosure.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum RemoteError {
    /// Local bounds or the manifest timing profile are incompatible.
    Configuration,
    /// The bucket has versioning or its conditional writes failed the probe.
    UnsupportedStorage,
    /// The expected active generation changed.
    Conflict,
    /// The generation's read or publication window has expired.
    Expired,
    /// The required manifest or artifact is absent.
    Missing,
    /// The network request or its streamed response exceeded its deadline.
    Timeout,
    /// The storage service could not complete the operation.
    Unavailable,
    /// Returned bytes, metadata, or the archive root failed validation.
    Integrity,
    /// Cleanup has yet to observe the complete retirement interval.
    Retained,
    /// Too many outstanding publications require cleanup.
    Capacity,
}

/// Private failure of a remote metadata projection by a trusted host.
#[cfg(feature = "export")]
#[derive(Debug)]
pub enum RemoteDescriptionError {
    /// The reader's storage or lifetime prevented the projection.
    Archive(RemoteError),
    /// The checked projection was denied or could not be completed.
    Projection(crate::export::ExportError),
}

impl fmt::Display for RemoteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "GOLC remote operation: {self:?}")
    }
}

impl RemoteError {
    pub(super) fn io(self) -> io::Error {
        let kind = match self {
            Self::Timeout | Self::Expired => io::ErrorKind::TimedOut,
            Self::Missing => io::ErrorKind::NotFound,
            Self::Integrity => io::ErrorKind::InvalidData,
            _ => io::ErrorKind::Other,
        };
        io::Error::new(kind, self)
    }
}

impl std::error::Error for RemoteError {}

/// Metrics from exact archive GETs and the verified content caches.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ReadMetrics {
    /// Range GET operations started by the adapter, excluding SDK retries.
    pub requests: u64,
    /// Successful response body bytes, excluding HTTP headers.
    pub bytes: u64,
    /// Manifest GET operations started by the adapter.
    pub manifest_requests: u64,
    /// Successfully loaded manifest bytes, excluding HTTP headers.
    pub manifest_bytes: u64,
    /// Fragment hits in process memory.
    pub ram_hits: u64,
    /// Fragment hits on the local SSD.
    pub disk_hits: u64,
    /// Requested fragments absent from both caches.
    pub misses: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Artifact {
    pub(super) id: Generation,
    pub(super) pin: [u8; 32],
    pub(super) bytes: u64,
    pub(super) etag: Box<str>,
    pub(super) provenance: Option<PublicationProvenance>,
}
