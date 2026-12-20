//! Registry is the sole writer of the trusted volume. Vision mounts it
//! read-only. Files appear atomically after a complete manifest verification.

mod manifest;

use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{BufWriter, Read, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use async_trait::async_trait;
use aws_sdk_s3::Client;
use manifest::SnapshotManifest;
use sha2::{Digest, Sha256};
use tokio::runtime::Handle;
use tokio::sync::{Semaphore, oneshot};

use crate::application::ports::models::ModelArtifacts;
use crate::domain::identity::valid_tenant;
use crate::domain::models::{Capability, LocalDeployment, ModelArtifact};

const MAX_SNAPSHOT: u64 = 16 * 1024 * 1024 * 1024;
const MAX_OWNER: u64 = 4 * MAX_SNAPSHOT;
const RATE: u64 = 128 * 1024 * 1024;
const MANIFEST_LIMIT: i64 = 64 * 1024;

/// Fixed bucket and mount. Neither is supplied by model declarations.
pub struct S3ModelArtifacts {
    client: Client,
    bucket: String,
    root: PathBuf,
    admission: Arc<Semaphore>,
}

impl S3ModelArtifacts {
    /// Bind an operator-owned volume and dedicated model bucket.
    ///
    /// # Errors
    /// Rejects ambiguous storage names, aliases and non-directory mounts.
    pub fn new(client: Client, bucket: &str, root: &Path) -> Result<Self> {
        ensure!(
            (3..=63).contains(&bucket.len()) &&
                bucket.bytes().all(|b| b.is_ascii_lowercase() ||
                    b.is_ascii_digit() ||
                    b == b'-'),
            "Invalid model bucket"
        );
        let root = snapshot_root(root)?;
        Ok(Self {
            client,
            bucket: bucket.to_owned(),
            root,
            admission: Arc::new(Semaphore::new(1)),
        })
    }
}

fn snapshot_root(path: &Path) -> Result<PathBuf> {
    let mut components = path.components();
    ensure!(
        components.next() == Some(Component::RootDir),
        "Absolute model volume required"
    );
    let mut root = PathBuf::from("/");
    for component in components {
        let Component::Normal(name) = component else {
            anyhow::bail!("Invalid model volume component");
        };
        root.push(name);
    }
    ensure!(
        root.parent().is_some() && root.as_os_str() == path.as_os_str(),
        "Invalid model volume"
    );
    ensure!(
        root.symlink_metadata()?.is_dir() && root.canonicalize()? == root,
        "Invalid model volume mount"
    );
    Ok(root)
}

#[async_trait]
impl ModelArtifacts for S3ModelArtifacts {
    async fn purge(&self, tenant: &str) -> Result<()> {
        ensure!(valid_tenant(tenant), "Invalid model tenant");
        let permit = Arc::clone(&self.admission)
            .try_acquire_owned()
            .context("Model importer busy")?;
        super::lakefs::S3TenantDirectory::purge_model_staging(
            &self.client,
            &self.bucket,
            tenant,
        )
        .await?;
        let tenants = self.root.join("tenants");
        let target = tenants.join(tenant);
        tokio::task::spawn_blocking(move || -> Result<()> {
            let _permit = permit;
            if tenants.try_exists()? {
                ensure!(
                    tenants.symlink_metadata()?.is_dir(),
                    "Invalid tenant snapshot root"
                );
                if target.try_exists()? {
                    ensure!(
                        target.symlink_metadata()?.is_dir(),
                        "Invalid model owner directory"
                    );
                    fs::remove_dir_all(target)?;
                }
            }
            Ok(())
        })
        .await?
    }

    async fn install(
        &self,
        tenant: Option<&str>,
        deployment: LocalDeployment<'_>,
    ) -> Result<()> {
        ensure!(tenant.is_none_or(valid_tenant), "Invalid model owner");
        let LocalDeployment {
            runtime,
            artifact,
            definition,
            gpus,
        } = deployment;
        ensure!(
            runtime != "gliner" || tenant.is_none(),
            "Private detector requires operator"
        );
        if runtime == "llama-gguf" {
            ensure!(
                definition.capabilities == [Capability::Generation] &&
                    definition.modalities == ["text"] &&
                    definition.max_batch == 1 &&
                    !definition.streaming &&
                    (512..=8192).contains(&definition.context) &&
                    gpus == 0,
                "Unsupported local generation configuration"
            );
        }
        artifact.validate()?;
        let permit = Arc::clone(&self.admission)
            .try_acquire_owned()
            .context("Model importer busy")?;
        let scope = tenant.map_or_else(
            || "platform".to_owned(),
            |id| format!("tenants/{id}"),
        );
        let (cancel, stopped) = oneshot::channel::<()>();
        let mut job = Transfer {
            client: self.client.clone(),
            bucket: self.bucket.clone(),
            root: self.root.clone(),
            scope,
            artifact: artifact.clone(),
            runtime: runtime.to_owned(),
            handle: Handle::try_current()?,
            stopped,
            start: Instant::now(),
            bytes: 0,
        };
        let outcome = tokio::task::spawn_blocking(move || {
            let _permit = permit;
            job.install()
        })
        .await?;
        drop(cancel);
        outcome
    }
}

struct Transfer {
    client: Client,
    bucket: String,
    root: PathBuf,
    scope: String,
    artifact: ModelArtifact,
    runtime: String,
    handle: Handle,
    stopped: oneshot::Receiver<()>,
    start: Instant,
    bytes: u64,
}

impl Transfer {
    fn install(&mut self) -> Result<()> {
        let mut owner = self.root.clone();
        for part in self.scope.split('/') {
            owner = snapshot_child(&owner, part)?;
            fs::create_dir_all(&owner)?;
            ensure!(
                owner.symlink_metadata()?.is_dir(),
                "Invalid snapshot directory"
            );
        }
        let target = snapshot_child(&owner, &self.artifact.weights)?;
        ensure!(!target.is_symlink(), "Invalid snapshot link");
        if target.try_exists()? {
            return self.check_existing(&target);
        }
        let occupied = usage(&owner, 0)?;
        ensure!(occupied < MAX_OWNER, "Model storage quota exceeded");
        let draft = owner.join(format!(".import-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&draft)?;
        let result =
            self.download(&draft, MAX_OWNER - occupied).and_then(|()| {
                fs::rename(&draft, &target)?;
                Ok(())
            });
        if result.is_err() {
            fs::remove_dir_all(&draft)?;
        }
        result
    }

    fn check_existing(&mut self, target: &Path) -> Result<()> {
        let mut manifest = BTreeMap::new();
        self.measure(target, "", &mut manifest)?;
        SnapshotManifest::checked(
            manifest,
            &self.runtime,
            &self.artifact,
            self.scope == "platform",
        )?;
        Ok(())
    }

    fn measure(
        &mut self,
        root: &Path,
        prefix: &str,
        manifest: &mut BTreeMap<String, String>,
    ) -> Result<()> {
        ensure!(root.symlink_metadata()?.is_dir(), "Invalid snapshot root");
        let mut buffer = vec![0u8; 256 * 1024];
        for entry in fs::read_dir(root)? {
            let entry = entry?;
            let name = entry
                .file_name()
                .into_string()
                .map_err(|_| anyhow::anyhow!("Invalid snapshot name"))?;
            let kind = entry.file_type()?;
            if kind.is_dir() &&
                prefix.is_empty() &&
                name == "onnx" &&
                self.runtime == "bge"
            {
                self.measure(&root.join("onnx"), "onnx/", manifest)?;
                continue;
            }
            let relative = format!("{prefix}{name}");
            ensure!(
                kind.is_file() &&
                    manifest.len() < 256 &&
                    manifest::allowed(
                        &relative,
                        &self.runtime,
                        self.scope == "platform"
                    ),
                "Invalid model asset"
            );
            let mut file = File::open(snapshot_child(root, &name)?)?;
            let mut sha = Sha256::new();
            loop {
                let read = file.read(&mut buffer)?;
                if read == 0 {
                    break;
                }
                self.charge(read, MAX_SNAPSHOT)?;
                sha.update(buffer.get(..read).context("Invalid asset read")?);
            }
            manifest.insert(relative, format!("{:x}", sha.finalize()));
        }
        Ok(())
    }

    fn charge(&mut self, size: usize, limit: u64) -> Result<()> {
        ensure!(
            matches!(
                self.stopped.try_recv(),
                Err(oneshot::error::TryRecvError::Empty)
            ) && self.start.elapsed() < Duration::from_secs(900),
            "Model import interrupted"
        );
        self.bytes = self
            .bytes
            .checked_add(u64::try_from(size)?)
            .context("Snapshot overflow")?;
        ensure!(
            self.bytes <= limit && self.bytes <= MAX_SNAPSHOT,
            "Snapshot quota exceeded"
        );
        let expected = Duration::from_millis(self.bytes * 1000 / RATE);
        if let Some(wait) = expected.checked_sub(self.start.elapsed()) {
            std::thread::sleep(wait);
        }
        Ok(())
    }

    fn object(
        &self,
        name: &str,
        limit: u64,
    ) -> Result<aws_sdk_s3::primitives::ByteStream> {
        let key =
            format!("staging/{}/{}/{name}", self.scope, self.artifact.weights);
        let object = self.handle.block_on(
            self.client
                .get_object()
                .bucket(&self.bucket)
                .key(key)
                .send(),
        )?;
        let length = u64::try_from(
            object
                .content_length()
                .context("Missing model asset length")?,
        )?;
        ensure!((1..=limit).contains(&length), "Invalid model asset length");
        Ok(object.body)
    }

    fn download(&mut self, draft: &Path, limit: u64) -> Result<()> {
        let mut source =
            self.object("manifest.json", u64::try_from(MANIFEST_LIMIT)?)?;
        let mut bytes = Vec::new();
        while let Some(chunk) = self.handle.block_on(source.next()) {
            let chunk = chunk?;
            ensure!(
                bytes.len() + chunk.len() <= usize::try_from(MANIFEST_LIMIT)?,
                "Oversized manifest"
            );
            bytes.extend_from_slice(&chunk);
        }
        let manifest = SnapshotManifest::parse(
            &bytes,
            &self.runtime,
            &self.artifact,
            self.scope == "platform",
        )?;
        for (name, expected) in manifest.files() {
            let mut body =
                self.object(name, limit.min(MAX_SNAPSHOT) - self.bytes)?;
            let path = draft.join(name);
            fs::create_dir_all(path.parent().context("Invalid asset path")?)?;
            let mut output =
                BufWriter::with_capacity(256 * 1024, File::create_new(path)?);
            let mut sha = Sha256::new();
            while let Some(chunk) = self.handle.block_on(body.next()) {
                let chunk = chunk?;
                self.charge(chunk.len(), limit)?;
                sha.update(&chunk);
                output.write_all(&chunk)?;
            }
            ensure!(
                format!("{:x}", sha.finalize()) == expected,
                "Model asset digest mismatch"
            );
            output.flush()?;
            output.get_ref().sync_all()?;
        }
        Ok(())
    }
}

fn snapshot_child(parent: &Path, name: &str) -> Result<PathBuf> {
    if name.contains("..") ||
        name.is_empty() ||
        name == "." ||
        name.contains(['/', '\\']) ||
        name.contains('\0')
    {
        anyhow::bail!("Invalid snapshot component");
    }
    Ok(parent.join(name))
}

fn usage(path: &Path, depth: u8) -> Result<u64> {
    ensure!(depth <= 2, "Invalid snapshot structure");
    let mut total = 0u64;
    for (index, entry) in fs::read_dir(path)?.enumerate() {
        ensure!(index < 512, "Model file quota exceeded");
        let entry = entry?;
        let kind = entry.file_type()?;
        let size = if kind.is_dir() {
            usage(&entry.path(), depth + 1)?
        } else {
            ensure!(kind.is_file(), "Invalid storage entry");
            entry.metadata()?.len()
        };
        total = total.checked_add(size).context("Storage quota overflow")?;
    }
    Ok(total)
}
