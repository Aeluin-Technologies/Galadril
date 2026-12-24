//! Create-only pages on a deployment-owned private, quota-limited volume.

use std::fs::{File, OpenOptions, hard_link, remove_file};
use std::io::{ErrorKind, Read, Write};
use std::path::PathBuf;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use tokio::sync::Semaphore;
use uuid::Uuid;

use crate::application::usecases::gol::EvidencePages;

struct Volume {
    root: PathBuf,
    slots: Semaphore,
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

    fn path(&self, id: [u8; 32]) -> PathBuf {
        use base64::Engine as _;
        self.root
            .join(base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(id))
    }

    fn read(&self, id: [u8; 32]) -> Result<Vec<u8>> {
        let path = self.path(id);
        ensure!(path.symlink_metadata()?.is_file(), "Invalid evidence page");
        let mut bytes = Vec::new();
        File::open(path)?.take(32769).read_to_end(&mut bytes)?;
        ensure!((1..=32768).contains(&bytes.len()), "Invalid evidence page");
        Ok(bytes)
    }

    fn publish(&self, id: [u8; 32], data: &[u8]) -> Result<()> {
        ensure!((1..=32768).contains(&data.len()), "Invalid evidence page");
        let stage = self.root.join(format!(".pending-{}", Uuid::new_v4()));
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&stage)?;
        let result = (|| -> Result<()> {
            file.write_all(data)?;
            file.sync_all()?;
            match hard_link(&stage, self.path(id)) {
                Ok(()) => {},
                Err(error) if error.kind() == ErrorKind::AlreadyExists => {
                    ensure!(
                        self.read(id)? == data,
                        "Conflicting evidence page"
                    );
                },
                Err(error) => return Err(error.into()),
            }
            Ok(())
        })();
        remove_file(stage)?;
        result?;
        File::open(&self.root)?.sync_all()?;
        Ok(())
    }
}

impl EvidencePages for Volume {
    fn insert(&self, id: [u8; 32], data: &[u8]) -> Result<()> {
        self.blocking(|| self.publish(id, data))
    }

    fn fetch(&self, id: [u8; 32]) -> Result<Vec<u8>> {
        self.blocking(|| self.read(id))
    }
}

#[cfg(all(test, unix))]
mod tests {
    use std::fs::{DirBuilder, remove_dir, remove_file};
    use std::os::unix::fs::DirBuilderExt;

    use super::*;

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn private_pages_survive_restart_and_reject_conflicts() -> Result<()>
    {
        let root = std::env::temp_dir()
            .canonicalize()?
            .join(Uuid::new_v4().to_string());
        DirBuilder::new().mode(0o700).create(&root)?;
        let address = [7; 32];
        let first = Volume::open(root.clone())?;
        first.insert(address, b"immutable")?;
        drop(first);
        let reopened = Volume::open(root.clone())?;
        reopened.insert(address, b"immutable")?;
        assert!(reopened.insert(address, b"replacement").is_err());
        assert_eq!(reopened.fetch(address)?, b"immutable");
        assert!(reopened.fetch([8; 32]).is_err());
        assert!(reopened.insert([8; 32], &vec![1; 32769]).is_err());
        remove_file(reopened.path(address))?;
        remove_dir(root)?;
        Ok(())
    }
}
