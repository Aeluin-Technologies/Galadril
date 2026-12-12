//! Read Registry and GOL deployment inputs from the service's dedicated
//! mounts.

use std::fs::{self, File};
use std::io::{self, Read};
use std::path::Path;

/// Selects a deployment mount independently of the configured path string.
#[derive(Clone, Copy)]
pub enum DeploymentFile {
    /// Approved compiler and runtime authority.
    Authority,
    /// Gateway's immutable runtime profile.
    Runtime,
    /// Private Registry source channel credential.
    RegistryKey,
    /// Private Vision worker channel credential.
    WorkerKey,
    /// Operator-approved executable algorithm catalog.
    ExecutableCapabilityCatalog,
    /// Operator-approved tenant vector spaces.
    EmbeddingCatalog,
    /// Gateway provenance signing credential.
    EffectKey,
}

impl DeploymentFile {
    /// Returns an approved literal path for this input kind.
    ///
    /// # Errors
    ///
    /// Returns [`io::ErrorKind::PermissionDenied`] if the configured path
    /// does not exactly match an approved mount for this input kind.
    pub fn approved_path(
        self,
        configured: &Path,
    ) -> io::Result<&'static Path> {
        let mounts: &[&str] = match self {
            Self::Authority => &[
                "/etc/gol/gol-authorities.json",
                "/etc/galadril/gol-authorities.json",
                "/e2e/gol-authorities.json",
            ],
            Self::Runtime => &[
                "/etc/gol/gol-runtime.json",
                "/etc/galadril/gol-runtime.json",
                "/e2e/gol-runtime.json",
            ],
            Self::ExecutableCapabilityCatalog => &[
                "/etc/galadril/executable-capabilities.json",
                "/e2e/executable-capabilities.json",
            ],
            Self::EmbeddingCatalog => &[
                "/etc/galadril/embedding-profiles.json",
                "/e2e/embedding-profiles.json",
            ],
            Self::RegistryKey => &["/run/registry-secrets/gateway-key"],
            Self::WorkerKey => &["/run/gol-worker-secrets/worker-key"],
            Self::EffectKey => &["/run/secrets/gol-effect-key"],
        };
        mounts
            .iter()
            .find_map(|mount| {
                let approved = Path::new(mount);
                (configured.as_os_str() == approved.as_os_str())
                    .then_some(approved)
            })
            .ok_or_else(|| {
                io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "Unapproved deployment mount",
                )
            })
    }

    /// Reads at most the approved byte budget, including if the file grows.
    ///
    /// # Errors
    ///
    /// Returns [`io::ErrorKind::InvalidData`] for a non-regular file or a
    /// file beyond this input's byte budget. Propagates the mount check and
    /// filesystem errors from metadata, opening, and reading the file.
    pub fn read(self, configured: &Path) -> io::Result<Vec<u8>> {
        let path = self.approved_path(configured)?;
        let limit = match self {
            Self::Authority | Self::Runtime | Self::EmbeddingCatalog => {
                1024 * 1024
            },
            Self::ExecutableCapabilityCatalog => 256 * 1024,
            Self::RegistryKey | Self::WorkerKey | Self::EffectKey => 32,
        };
        // Kubernetes rotates projected files using symlinks inside its mounts.
        // Reject special files while allowing those deployment-owned links.
        if !fs::metadata(path)?.is_file() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Deployment input is not a regular file",
            ));
        }
        let file = File::open(path)?;
        let metadata = file.metadata()?;
        if !metadata.is_file() || metadata.len() > limit {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Deployment input exceeds its file budget",
            ));
        }
        let mut bytes = Vec::new();
        file.take(limit + 1).read_to_end(&mut bytes)?;
        if bytes.len() as u64 > limit {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Deployment input exceeds its byte budget",
            ));
        }
        Ok(bytes)
    }
}

impl DeploymentFile {
    /// Requires the exact key size regardless of the file's reported length.
    ///
    /// # Errors
    ///
    /// Returns [`io::ErrorKind::InvalidInput`] for a non-credential input
    /// kind, or [`io::ErrorKind::InvalidData`] if the credential does not
    /// contain exactly 32 bytes. Propagates the errors from [`Self::read`].
    pub fn read_key(self, configured: &Path) -> io::Result<[u8; 32]> {
        if matches!(
            self,
            Self::Authority |
                Self::Runtime |
                Self::EmbeddingCatalog |
                Self::ExecutableCapabilityCatalog
        ) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "Deployment input is not a credential",
            ));
        }
        self.read(configured)?.try_into().map_err(|_| {
            io::Error::new(
                io::ErrorKind::InvalidData,
                "Deployment credential must contain 32 bytes",
            )
        })
    }
}
