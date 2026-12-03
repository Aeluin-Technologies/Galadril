//! Pure async system file discovery and pipeline structure parsing.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use config::{Config, File, FileFormat};

use crate::domain::models::PipelineConfig;

/// Parses raw YAML payloads into structured pipeline models.
///
/// # Errors
///
/// Returns an error if the YAML cannot be loaded or decoded as a pipeline
/// configuration.
pub fn parse_tenant_pipeline(yaml_content: &str) -> Result<PipelineConfig> {
    let builder = Config::builder()
        .add_source(File::from_str(yaml_content, FileFormat::Yaml));

    let built_config = builder.build().context(
        "Failed to build dynamic config-rs layer for tenant pipeline",
    )?;

    built_config
        .try_deserialize()
        .context("Failed to deserialize PipelineConfig from YAML buffer")
}

/// Discover Avro files below the root, visiting each canonical path once.
///
/// # Errors
///
/// Returns an error if the root cannot be resolved or a discovered schema
/// cannot be read.
pub async fn discover_local_schemas(
    root_dir: impl AsRef<Path>,
) -> Result<Vec<(PathBuf, String)>> {
    let root = tokio::fs::canonicalize(root_dir.as_ref())
        .await
        .context("Failed to resolve schema root")?;
    if !tokio::fs::metadata(&root).await?.is_dir() {
        return Ok(Vec::new());
    }

    let mut pending = vec![root.clone()];
    let mut visited = HashSet::from([root.clone()]);
    let mut discovered = Vec::new();

    while let Some(directory) = pending.pop() {
        let mut entries = match tokio::fs::read_dir(&directory).await {
            Ok(entries) => entries,
            Err(error) => {
                tracing::warn!(
                    event.name = "schema.directory.unreadable",
                    error.kind = ?error.kind(),
                );
                continue;
            },
        };

        while let Some(entry) = entries
            .next_entry()
            .await
            .context("Failed to iterate schema directory")?
        {
            let Some(path) =
                canonical_path_under_root(&root, &entry.path()).await
            else {
                continue;
            };
            if !visited.insert(path.clone()) {
                continue;
            }

            let metadata = match tokio::fs::metadata(&path).await {
                Ok(metadata) => metadata,
                Err(error) => {
                    tracing::debug!(
                        event.name = "schema.path.unavailable",
                        error.kind = ?error.kind(),
                    );
                    continue;
                },
            };

            if metadata.is_dir() {
                pending.push(path);
            } else if metadata.is_file() &&
                path.extension()
                    .is_some_and(|extension| extension == "avsc")
            {
                let content = tokio::fs::read_to_string(&path)
                    .await
                    .context("Failed to read discovered Avro schema")?;
                tracing::debug!(event.name = "schema.file.loaded");
                discovered.push((path, content));
            }
        }
    }

    Ok(discovered)
}

async fn canonical_path_under_root(
    root: &Path,
    candidate: &Path,
) -> Option<PathBuf> {
    let canonical = match tokio::fs::canonicalize(candidate).await {
        Ok(path) => path,
        Err(error) => {
            tracing::debug!(
                event.name = "schema.path.unavailable",
                error.kind = ?error.kind(),
            );
            return None;
        },
    };

    if !canonical.starts_with(root) {
        tracing::warn!(event.name = "schema.directory.traversal_blocked");
        return None;
    }

    Some(canonical)
}

#[cfg(test)]
mod tests {
    #[cfg(unix)]
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::{fs, io};

    use super::*;

    static TEST_COUNTER: AtomicUsize = AtomicUsize::new(0);

    struct TestDirGuard {
        path: PathBuf,
    }

    impl TestDirGuard {
        fn new() -> io::Result<Self> {
            let count = TEST_COUNTER.fetch_add(1, Ordering::SeqCst);
            let mut raw_path = std::env::temp_dir();
            raw_path.push(format!(
                "galadril_async_schemas_{}_{}",
                std::process::id(),
                count
            ));
            Self::create(raw_path)
        }

        /// Owns the path only after creating a fresh directory.
        fn create(path: PathBuf) -> io::Result<Self> {
            let mut builder = fs::DirBuilder::new();
            #[cfg(unix)]
            builder.mode(0o700);
            builder.recursive(false).create(&path)?;
            Ok(Self { path })
        }
    }

    impl Drop for TestDirGuard {
        fn drop(&mut self) {
            if let Err(error) = fs::remove_dir_all(&self.path) {
                tracing::warn!(
                    event.name = "schema.test_directory.cleanup_failed",
                    error.kind = ?error.kind(),
                );
            }
        }
    }

    #[test]
    fn refuses_an_existing_test_directory() -> Result<()> {
        let owner = TestDirGuard::new()?;
        let occupied = owner.path.join("occupied");
        fs::create_dir(&occupied)?;
        let marker = occupied.join("marker.txt");
        fs::write(&marker, "existing content")?;

        let result = TestDirGuard::create(occupied);

        assert!(
            matches!(&result, Err(error) if error.kind() == io::ErrorKind::AlreadyExists),
            "an existing directory must be rejected"
        );
        assert_eq!(fs::read_to_string(marker)?, "existing content");
        Ok(())
    }

    #[cfg(unix)]
    #[test]
    fn creates_a_private_test_directory() -> Result<()> {
        let guard = TestDirGuard::new()?;

        assert_eq!(fs::metadata(&guard.path)?.permissions().mode() & 0o077, 0);
        Ok(())
    }

    #[tokio::test]
    async fn discovers_local_schemas_async_and_recursively() -> Result<()> {
        let guard = TestDirGuard::new()?;
        let root = guard.path.canonicalize()?;
        let subdirectory = root.join("nested").join("avro");
        fs::create_dir_all(&subdirectory)?;
        let root_schema = root.join("root.avsc");
        let nested_schema = subdirectory.join("nested.avsc");
        fs::write(&root_schema, "root-content")?;
        fs::write(&nested_schema, "nested-content")?;
        fs::write(subdirectory.join("ignored.txt"), "ignore-me")?;

        let mut discovered = discover_local_schemas(&root).await?;
        discovered.sort_unstable();

        assert_eq!(
            discovered,
            vec![
                (nested_schema, "nested-content".into()),
                (root_schema, "root-content".into()),
            ]
        );
        Ok(())
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn discovers_aliased_schema_paths_once() -> Result<()> {
        let guard = TestDirGuard::new()?;
        let directory = guard.path.canonicalize()?.join("canonical");
        fs::create_dir_all(&directory)?;
        let file = directory.join("record.avsc");
        fs::write(&file, "schema")?;
        std::os::unix::fs::symlink(&directory, guard.path.join("alias"))?;

        let discovered = discover_local_schemas(&guard.path).await?;

        assert_eq!(discovered, vec![(file, "schema".to_owned())]);
        Ok(())
    }
}
