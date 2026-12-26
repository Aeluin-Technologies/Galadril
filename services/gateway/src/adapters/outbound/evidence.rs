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
    Ok(Some(Arc::new(Volume::open(
        approved_mount(&path)?.to_owned(),
    )?)))
}

fn approved_mount(value: &std::ffi::OsStr) -> Result<&'static Path> {
    ["/var/lib/galadril/evidence", "/evidence"]
        .into_iter()
        .map(Path::new)
        .find(|mount| mount.as_os_str() == value)
        .context("Unapproved evidence mount")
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
        reserve: usize,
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
            if let Some(stage) = Self::pending_stage(&entry.file_name()) &&
                entry.file_type()?.is_file()
            {
                remove_file(directory.join(stage))?;
                continue;
            }
            remaining = remaining
                .checked_sub(1)
                .context("Tenant evidence capacity")?;
        }
        // Count all existing pages under the same cross-replica lock.
        // At saturation, a fully deduplicated batch still needs zero slots.
        let remaining = remaining.saturating_sub(reserve);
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

    fn pending_stage(name: &std::ffi::OsStr) -> Option<String> {
        let suffix = name.to_str()?.strip_prefix(".pending-")?;
        let id = Uuid::parse_str(suffix).ok()?;
        if id.get_version_num() != 4 ||
            id.get_variant() != uuid::Variant::RFC4122
        {
            return None;
        }
        let stage = Self::stage_name(id);
        (name == std::ffi::OsStr::new(&stage)).then_some(stage)
    }

    fn stage_name(id: Uuid) -> String {
        format!(".pending-{id}")
    }

    fn create(directory: &Path, path: &Path, data: &[u8]) -> Result<()> {
        let stage = directory.join(Self::stage_name(Uuid::new_v4()));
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
        self.blocking(|| self.publish(&self.directory(tenant)?, pages, 0))
    }

    fn insert_knowledge(
        &self,
        tenant: &str,
        pages: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        let reserve = self.limit - self.limit / 4;
        self.blocking(|| {
            self.publish(&self.directory(tenant)?, pages, reserve)
        })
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

/// Opens a separate volume handle for an integration-test Gateway replica.
///
/// # Errors
///
/// Rejects missing or non-private fixture directories.
#[cfg(test)]
pub(crate) fn test_replica(root: &Path) -> Result<Arc<dyn EvidencePages>> {
    Ok(Arc::new(Volume::open(root.canonicalize()?)?))
}

#[cfg(all(test, unix))]
mod tests {
    use std::os::unix::fs::PermissionsExt;

    use super::*;

    fn private_volume() -> Result<tempfile::TempDir> {
        Ok(tempfile::Builder::new()
            .permissions(std::fs::Permissions::from_mode(0o700))
            .tempdir()?)
    }

    #[test]
    fn only_exact_deployment_mounts_enable_evidence() -> Result<()> {
        for mount in ["/var/lib/galadril/evidence", "/evidence"] {
            assert_eq!(approved_mount(mount.as_ref())?, Path::new(mount));
        }
        for path in [
            "",
            "/",
            "/tmp",
            "evidence",
            "/evidence/",
            "/evidence/../x",
            "/evidence/sub",
        ] {
            assert!(approved_mount(path.as_ref()).is_err());
        }
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
        let link = root.join("alias");
        std::os::unix::fs::symlink(&root, &link)?;
        assert!(Volume::open(link).is_err());
        std::fs::set_permissions(
            &root,
            std::fs::Permissions::from_mode(0o750),
        )?;
        assert!(Volume::open(root).is_err());
        Ok(())
    }

    #[test]
    fn independent_replicas_serialize_conflicts_and_quota_per_tenant()
    -> Result<()> {
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
        let mut first = Volume::open(root.clone())?;
        let mut second = Volume::open(root.clone())?;
        first.limit = 1;
        second.limit = 1;

        for (tenant, other_id, other_data) in [
            ("duplicate", [1; 32], b"left".as_slice()),
            ("conflict", [1; 32], b"right".as_slice()),
            ("quota", [2; 32], b"right".as_slice()),
        ] {
            let start = std::sync::Barrier::new(2);
            let (left, right) = std::thread::scope(|scope| -> Result<_> {
                let concurrent =
                    std::thread::Builder::new().spawn_scoped(scope, || {
                        start.wait();
                        first.insert(tenant, &[([1; 32], b"left")])
                    })?;
                start.wait();
                let right = second.insert(tenant, &[(other_id, other_data)]);
                let left = concurrent
                    .join()
                    .map_err(|_| anyhow::anyhow!("replica failed"))?;
                Ok((left, right))
            })?;
            let reopened = Volume::open(root.clone())?;
            assert_eq!(reopened.directory(tenant)?.read_dir()?.count(), 1);
            if tenant == "duplicate" {
                left?;
                right?;
                assert_eq!(reopened.fetch(tenant, [1; 32])?, b"left");
                continue;
            }

            assert_ne!(left.is_ok(), right.is_ok());
            let (id, value, missing, refused) = if left.is_ok() {
                ([1; 32], b"left".as_slice(), other_id, right)
            } else {
                (other_id, other_data, [1; 32], left)
            };
            let reason = refused.err().context("missing replica refusal")?;
            assert_eq!(reopened.fetch(tenant, id)?, value);
            if tenant == "quota" {
                assert_eq!(reason.to_string(), "Tenant evidence capacity");
                assert!(reopened.fetch(tenant, missing).is_err());
            } else {
                assert_eq!(reason.to_string(), "Conflicting evidence page");
            }
        }
        assert_eq!(second.fetch("duplicate", [1; 32])?, b"left");
        volume.close()?;
        Ok(())
    }

    #[test]
    fn restart_reclaims_hard_link_aliases_without_removing_published_pages()
    -> Result<()> {
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
        let first = Volume::open(root.clone())?;
        let id = [1; 32];
        first.insert("a", &[(id, b"immutable")])?;
        let directory = first.directory("a")?;
        let stage = directory.join(Volume::stage_name(Uuid::new_v4()));
        hard_link(Volume::path(&directory, id), &stage)?;
        drop(first);

        let mut reopened = Volume::open(root)?;
        reopened.limit = 1;
        reopened.insert("a", &[(id, b"immutable")])?;
        assert!(!stage.try_exists()?);
        assert_eq!(reopened.fetch("a", id)?, b"immutable");
        volume.close()?;
        Ok(())
    }

    #[test]
    fn tenant_and_page_aliases_never_admit_foreign_evidence() -> Result<()> {
        use std::os::unix::fs::symlink;

        let volume = private_volume()?;
        let store = Volume::open(volume.path().canonicalize()?)?;
        let id = [1; 32];
        store.insert("a", &[(id, b"immutable")])?;
        let owner = store.directory("a")?;
        symlink(&owner, store.directory("b")?)?;
        store.insert("c", &[([2; 32], b"local")])?;
        symlink(
            Volume::path(&owner, id),
            Volume::path(&store.directory("c")?, id),
        )?;
        for tenant in ["b", "c"] {
            assert!(store.fetch(tenant, id).is_err());
            assert!(store.insert(tenant, &[(id, b"immutable")]).is_err());
            assert!(store.insert(tenant, &[(id, b"replacement")]).is_err());
        }
        assert_eq!(store.fetch("a", id)?, b"immutable");
        assert_eq!(store.fetch("c", [2; 32])?, b"local");
        volume.close()?;
        Ok(())
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn restart_reassembles_every_signed_dependency_from_disk()
    -> Result<()> {
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
        crate::application::usecases::gol::exercise_evidence_restart(|| {
            Ok(Arc::new(Volume::open(root.clone())?))
        })?;
        let directory = Volume::open(root)?.directory("tenant_a")?;
        assert!(directory.read_dir()?.count() > 1);
        volume.close()?;
        Ok(())
    }

    #[test]
    fn operational_pages_keep_their_reserve_after_knowledge_saturation()
    -> Result<()> {
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
        let mut store = Volume::open(root.clone())?;
        store.limit = 8;
        let tenant = "first";
        let knowledge = ([1; 32], b"proof".as_slice());
        store.insert(tenant, &[([0; 32], b"value")])?;
        ensure!(
            store
                .insert_knowledge(tenant, &[knowledge, ([2; 32], b"other")])
                .is_err()
        );
        ensure!(store.fetch(tenant, knowledge.0).is_err());
        store.insert_knowledge(tenant, &[knowledge])?;
        ensure!(
            store
                .insert_knowledge(tenant, &[([2; 32], b"other")])
                .is_err()
        );
        for id in 2..8 {
            store.insert(tenant, &[([id; 32], b"ordinary")])?;
        }
        let mut reopened = Volume::open(root)?;
        reopened.limit = 8;
        ensure!(reopened.insert(tenant, &[([8; 32], b"excess")]).is_err());
        ensure!(
            reopened
                .insert_knowledge(tenant, &[([9; 32], b"excess")])
                .is_err()
        );
        reopened.insert_knowledge(tenant, &[knowledge])?;
        ensure!(reopened.fetch(tenant, knowledge.0)? == knowledge.1);
        ensure!(reopened.fetch(tenant, [7; 32])? == b"ordinary");
        reopened.insert_knowledge("second", &[knowledge])?;
        volume.close()?;
        Ok(())
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn private_pages_survive_restart_and_reject_conflicts() -> Result<()>
    {
        let volume = private_volume()?;
        let root = volume.path().canonicalize()?;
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
        let mut reopened = Volume::open(root)?;
        reopened.limit = 1;
        let interrupted = reopened
            .directory("a")?
            .join(format!(".pending-{}", Uuid::new_v4()));
        let foreign = reopened
            .directory("a")?
            .join(format!(".pending-{}", Uuid::new_v4().simple()));
        File::create(&foreign)?;
        reopened.limit = 2;
        File::create(&interrupted)?;
        reopened.insert("a", &[(address, b"immutable")])?;
        assert!(!interrupted.try_exists()?);
        assert!(foreign.try_exists()?);
        remove_file(foreign)?;
        reopened.limit = 1;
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
        volume.close()?;
        Ok(())
    }
}
