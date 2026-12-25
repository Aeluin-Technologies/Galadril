//! Create-only pages on a deployment-owned private, quota-limited volume.

use std::fs::{DirBuilder, File, OpenOptions, hard_link, remove_file};
use std::io::{ErrorKind, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use sha2::{Digest, Sha256};
use tokio::sync::Semaphore;
use uuid::Uuid;

use crate::application::usecases::gol::EvidencePages;

struct Volume {
    root: PathBuf,
    slots: Semaphore,
    limit: usize,
}

/// Configures the optional shared volume before accepting any requests.
///
/// # Errors
///
/// Refuses untrusted paths and non-private Unix directories.
pub(crate) fn configured() -> Result<Option<Arc<dyn EvidencePages>>> {
    let Some(path) = std::env::var_os("GOL_EVIDENCE_DIRECTORY") else {
        return Ok(None);
    };
    Ok(Some(Arc::new(Volume::open(PathBuf::from(path))?)))
}

impl Volume {
    fn open(root: PathBuf) -> Result<Self> {
        ensure!(
            root.is_absolute() && root.canonicalize()? == root,
            "Invalid evidence directory"
        );
        let meta = root.symlink_metadata()?;
        ensure!(meta.is_dir(), "Invalid evidence directory");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            ensure!(
                meta.permissions().mode() & 0o077 == 0,
                "Evidence directory must be private"
            );
        }
        Ok(Self {
            root,
            slots: Semaphore::new(16),
            limit: 32768,
        })
    }

    fn blocking<T>(&self, action: impl FnOnce() -> Result<T>) -> Result<T> {
        let _slot = self.slots.try_acquire().context("Evidence capacity")?;
        match tokio::runtime::Handle::try_current() {
            Ok(handle)
                if handle.runtime_flavor() ==
                    tokio::runtime::RuntimeFlavor::MultiThread =>
            {
                tokio::task::block_in_place(action)
            },
            Ok(_) => anyhow::bail!("Evidence requires blocking capacity"),
            Err(_) => action(),
        }
    }

    fn directory(&self, tenant: &str) -> Result<PathBuf> {
        ensure!((1..=128).contains(&tenant.len()), "Invalid evidence tenant");
        Ok(self
            .root
            .join(format!("{:x}", Sha256::digest(tenant.as_bytes()))))
    }

    fn path(directory: &Path, id: [u8; 32]) -> PathBuf {
        use base64::Engine as _;
        directory
            .join(base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(id))
    }

    fn read(path: &Path) -> Result<Vec<u8>> {
        ensure!(path.symlink_metadata()?.is_file(), "Invalid evidence page");
        let mut bytes = Vec::new();
        File::open(path)?.take(32769).read_to_end(&mut bytes)?;
        ensure!((1..=32768).contains(&bytes.len()), "Invalid evidence page");
        Ok(bytes)
    }

    fn publish(
        &self,
        directory: &Path,
        pages: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        ensure!(
            (1..=256).contains(&pages.len()),
            "Invalid evidence manifest"
        );
        let mut builder = DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        match builder.create(directory) {
            Ok(()) => {},
            Err(error) if error.kind() == ErrorKind::AlreadyExists => {},
            Err(error) => return Err(error.into()),
        }
        ensure!(
            directory.symlink_metadata()?.is_dir(),
            "Invalid tenant directory"
        );
        File::open(&self.root)?.sync_all()?;
        // All writers stage under this lock. Only unaddressable staging
        // names can be reclaimed without knowing every live signed root.
        let guard = File::open(directory)?;
        guard.lock()?;
        let mut remaining = self.limit;
        for entry in directory.read_dir()? {
            let entry = entry?;
            let name = entry.file_name();
            if name
                .to_str()
                .and_then(|value| value.strip_prefix(".pending-"))
                .is_some_and(|suffix| Uuid::parse_str(suffix).is_ok()) &&
                entry.file_type()?.is_file()
            {
                remove_file(entry.path())?;
                continue;
            }
            remaining = remaining
                .checked_sub(1)
                .context("Tenant evidence capacity")?;
        }
        let mut missing = std::collections::BTreeMap::new();
        for &(id, data) in pages {
            ensure!(
                (1..=32768).contains(&data.len()),
                "Invalid evidence page"
            );
            let path = Self::path(directory, id);
            if path.try_exists()? {
                ensure!(
                    Self::read(&path)? == data,
                    "Conflicting evidence page"
                );
            } else if let Some(previous) = missing.insert(path, data) {
                ensure!(previous == data, "Conflicting evidence page");
            }
            ensure!(missing.len() <= remaining, "Tenant evidence capacity");
        }
        for (path, data) in missing {
            Self::create(directory, &path, data)?;
        }
        guard.sync_all()?;
        Ok(())
    }

    fn create(directory: &Path, path: &Path, data: &[u8]) -> Result<()> {
        let stage = directory.join(format!(".pending-{}", Uuid::new_v4()));
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&stage)?;
        let result = (|| -> Result<()> {
            file.write_all(data)?;
            file.sync_all()?;
            hard_link(&stage, path)?;
            Ok(())
        })();
        remove_file(stage)?;
        result
    }
}

impl EvidencePages for Volume {
    fn insert(&self, tenant: &str, pages: &[([u8; 32], &[u8])]) -> Result<()> {
        self.blocking(|| self.publish(&self.directory(tenant)?, pages))
    }

    fn fetch(&self, tenant: &str, id: [u8; 32]) -> Result<Vec<u8>> {
        self.blocking(|| {
            let directory = self.directory(tenant)?;
            ensure!(
                directory.symlink_metadata()?.is_dir(),
                "Invalid tenant directory"
            );
            Self::read(&Self::path(&directory, id))
        })
    }
}

#[cfg(all(test, unix))]
mod tests {
    use std::fs::{DirBuilder, remove_dir, remove_file};
    use std::os::unix::fs::DirBuilderExt;

    use super::*;

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn restart_reassembles_every_signed_dependency_from_disk()
    -> Result<()> {
        let root = std::env::temp_dir()
            .canonicalize()?
            .join(Uuid::new_v4().to_string());
        DirBuilder::new().mode(0o700).create(&root)?;
        crate::application::usecases::gol::exercise_evidence_restart(|| {
            Ok(Arc::new(Volume::open(root.clone())?))
        })?;
        let directory = Volume::open(root.clone())?.directory("tenant_a")?;
        assert!(directory.read_dir()?.count() > 1);
        for page in directory.read_dir()? {
            remove_file(page?.path())?;
        }
        remove_dir(directory)?;
        remove_dir(root)?;
        Ok(())
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn private_pages_survive_restart_and_reject_conflicts() -> Result<()>
    {
        let root = std::env::temp_dir()
            .canonicalize()?
            .join(Uuid::new_v4().to_string());
        DirBuilder::new().mode(0o700).create(&root)?;
        let address = [7; 32];
        let mut first = Volume::open(root.clone())?;
        first.limit = 1;
        assert!(
            first
                .insert("a", &[(address, b"x"), (address, b"z")])
                .is_err()
        );
        assert!(first.fetch("a", address).is_err());
        first.insert(
            "a",
            &[(address, b"immutable"), (address, b"immutable")],
        )?;
        drop(first);
        let mut reopened = Volume::open(root.clone())?;
        reopened.limit = 1;
        let interrupted = reopened
            .directory("a")?
            .join(format!(".pending-{}", Uuid::new_v4()));
        File::create(&interrupted)?;
        reopened.insert("a", &[(address, b"immutable")])?;
        assert!(!interrupted.try_exists()?);
        reopened.insert("a", &[(address, b"immutable")])?;
        assert!(reopened.insert("a", &[(address, b"replacement")]).is_err());
        assert_eq!(reopened.fetch("a", address)?, b"immutable");
        assert!(reopened.fetch("b", address).is_err());
        assert!(reopened.insert("a", &[([8; 32], b"full")]).is_err());
        assert!(reopened.insert("b", &[([8; 32], &vec![1; 32769])]).is_err());
        assert!(
            reopened
                .insert("b", &[(address, b"b"), ([8; 32], b"full")])
                .is_err()
        );
        assert!(reopened.fetch("b", address).is_err());
        reopened.insert("b", &[(address, b"b")])?;
        assert_eq!(reopened.fetch("b", address)?, b"b");
        assert_eq!(reopened.fetch("a", address)?, b"immutable");
        for tenant in ["a", "b"] {
            let directory = reopened.directory(tenant)?;
            remove_file(Volume::path(&directory, address))?;
            remove_dir(directory)?;
        }
        remove_dir(root)?;
        Ok(())
    }
}
