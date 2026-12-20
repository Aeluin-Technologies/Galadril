//! Fixed kernel policy is applied before decoding any untrusted project.
use std::path::{Path, PathBuf};

use anyhow::{Context, Result, ensure};

#[derive(Debug)]
pub struct WorkerPaths {
    pub runtime: PathBuf,
    pub workspace: PathBuf,
    pub bundle: PathBuf,
    pub formats: PathBuf,
}

impl WorkerPaths {
    /// Only trusted orchestration supplies paths; model inputs cannot.
    ///
    /// # Errors
    ///
    /// Rejects overlapping or root directories, an incomplete offline
    /// runtime, and a nonempty workspace. Propagates file system errors.
    pub fn new(
        runtime: impl AsRef<Path>,
        workspace: impl AsRef<Path>,
    ) -> Result<Self> {
        let runtime = std::fs::canonicalize(runtime)?;
        let workspace = std::fs::canonicalize(workspace)?;
        ensure!(
            runtime.parent().is_some() && workspace.parent().is_some(),
            "Root directories cannot be worker resources"
        );
        ensure!(
            !runtime.starts_with(&workspace) &&
                !workspace.starts_with(&runtime),
            "Worker resources must be disjoint"
        );
        let bundle = runtime.join("bundle.ttb");
        ensure!(
            bundle.is_file() && runtime.join("compiler-worker").is_file(),
            "Offline runtime is incomplete"
        );
        if let Some(entry) = std::fs::read_dir(&workspace)?.next() {
            entry?;
            anyhow::bail!("Worker workspace must be empty");
        }
        let formats = workspace.join("formats");
        std::fs::create_dir(&formats)?;
        Ok(Self {
            runtime,
            workspace,
            bundle,
            formats,
        })
    }

    /// Loads the worker directories from the trusted process environment.
    ///
    /// # Errors
    ///
    /// Returns an error when either directory is missing from the environment
    /// or the paths fail [`Self::new`] validation.
    pub fn from_environment() -> Result<Self> {
        Self::new(
            std::env::var_os("DOCUMENT_COMPILER_WORKER_ROOTFS")
                .context("Worker runtime required")?,
            std::env::var_os("DOCUMENT_COMPILER_WORKSPACE")
                .context("Worker workspace required")?,
        )
    }
}

#[cfg(target_os = "linux")]
impl WorkerPaths {
    /// Enter the mandatory workspace profile before deserializing a project.
    ///
    /// # Errors
    /// Invalid launch metadata or a failed isolation control stops the worker.
    pub fn restrict(&self) -> Result<()> {
        galadril_native::restrict_workspace(
            std::env::var("DOCUMENT_COMPILER_PARENT_PID")?.parse()?,
            &self.runtime,
            &self.workspace,
        )
    }
}
