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
/// Kubernetes projections retain their public names for schema resolution.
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

    let mut pending = vec![(root.clone(), root.clone())];
    let mut visited = HashSet::from([root.clone()]);
    let mut discovered = Vec::new();

    while let Some((directory, public)) = pending.pop() {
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
            let name = entry.file_name();
            if name.as_encoded_bytes().starts_with(b"..") {
                continue;
            }
            let candidate = entry.path();
            let Some(path) =
                canonical_path_under_root(&root, &candidate).await
            else {
                continue;
            };
            let Some(alias) =
                schema_alias(&root, &candidate, &path, public.join(name))
                    .await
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
                pending.push((path, alias));
            } else if metadata.is_file() &&
                path.extension()
                    .is_some_and(|extension| extension == "avsc")
            {
                let content = tokio::fs::read_to_string(&path)
                    .await
                    .context("Failed to read discovered Avro schema")?;
                tracing::debug!(event.name = "schema.file.loaded");
                discovered.push((alias, content));
            }
        }
    }

    Ok(discovered)
}

// Only the public links of a projected volume name schemas. Never enumerate
// ..data or timestamped generations, or expose them through other symlinks.
async fn schema_alias(
    root: &Path,
    candidate: &Path,
    canonical: &Path,
    public: PathBuf,
) -> Option<PathBuf> {
    if candidate == canonical {
        return Some(public);
    }
    let name = candidate.file_name()?;
    let parent = candidate.parent()?;
    if !candidate.starts_with(root) || !canonical.starts_with(root) {
        return None;
    }
    let parent = tokio::fs::canonicalize(parent).await.ok()?;
    if !parent.starts_with(root) {
        return None;
    }
    if canonical.file_name() == Some(name) &&
        tokio::fs::read_link(parent.join(name)).await.ok()? ==
            Path::new("..data").join(name)
    {
        let active =
            tokio::fs::canonicalize(parent.join("..data")).await.ok()?;
        // A public link may name only a direct entry in this mount's
        // current generation, never a redirect into an older generation.
        return (active.parent() == Some(parent.as_path()) &&
            canonical.parent() == Some(active.as_path()))
        .then_some(public);
    }
    let relative = canonical.strip_prefix(root).ok()?;
    if relative
        .iter()
        .any(|part| part.as_encoded_bytes().starts_with(b".."))
    {
        return None;
    }
    Some(canonical.to_owned())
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
    use std::os::unix::fs::PermissionsExt;
    use std::{fs, io};

    use super::*;

    fn private_directory() -> tempfile::Builder<'static, 'static> {
        let mut builder = tempfile::Builder::new();
        builder.prefix("galadril_async_schemas_");
        #[cfg(unix)]
        builder.permissions(fs::Permissions::from_mode(0o700));
        builder
    }

    #[test]
    fn refuses_an_existing_test_directory() -> Result<()> {
        let owner = private_directory().tempdir()?;
        let occupied = owner.path().join("occupied");
        fs::create_dir(&occupied)?;
        let marker = occupied.join("marker.txt");
        fs::write(&marker, "existing content")?;

        let result = private_directory()
            .prefix("occupied")
            .rand_bytes(0)
            .tempdir_in(owner.path());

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
        let guard = private_directory().tempdir()?;

        assert_eq!(
            fs::metadata(guard.path())?.permissions().mode() & 0o077,
            0
        );
        Ok(())
    }

    #[tokio::test]
    async fn discovers_local_schemas_async_and_recursively() -> Result<()> {
        let guard = private_directory().tempdir()?;
        let root = guard.path().canonicalize()?;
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
    async fn config_map_exposes_only_current_public_schema_paths() -> Result<()>
    {
        use std::os::unix::fs::symlink;

        let guard = private_directory().tempdir()?;
        let root = guard.path().canonicalize()?.join("schemas");
        let mount = root.join("avro");
        let generation = "..2026_12_21_10_30_00.123456789";
        let current = mount.join(generation);
        let previous = mount.join("..2026_12_21_10_00_00.987654321");
        fs::create_dir_all(current.join("nested"))?;
        fs::create_dir_all(&previous)?;
        fs::write(previous.join("text.avsc"), "stale")?;
        fs::write(previous.join("redirect.avsc"), "stale")?;
        symlink(
            previous.join("redirect.avsc"),
            current.join("redirect.avsc"),
        )?;
        symlink("..data/redirect.avsc", mount.join("redirect.avsc"))?;
        symlink(previous.join("text.avsc"), mount.join("stale.avsc"))?;
        fs::write(current.join("text.avsc"), "active")?;
        fs::write(current.join("unprojected.avsc"), "hidden")?;
        fs::write(current.join("nested/event.avsc"), "event")?;
        let outside = guard.path().join("outside.avsc");
        fs::write(&outside, "outside")?;
        symlink(outside, current.join("outside.avsc"))?;
        symlink(generation, mount.join("..data"))?;
        for name in ["text.avsc", "nested", "outside.avsc"] {
            symlink(Path::new("..data").join(name), mount.join(name))?;
        }

        let mut discovered = discover_local_schemas(&root).await?;
        discovered.sort_unstable();
        assert_eq!(
            discovered,
            vec![
                (mount.join("nested/event.avsc"), "event".into()),
                (mount.join("text.avsc"), "active".into()),
            ]
        );
        Ok(())
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn discovers_aliased_schema_paths_once() -> Result<()> {
        let guard = private_directory().tempdir()?;
        let directory = guard.path().canonicalize()?.join("canonical");
        fs::create_dir_all(&directory)?;
        let file = directory.join("record.avsc");
        fs::write(&file, "schema")?;
        std::os::unix::fs::symlink(&directory, guard.path().join("alias"))?;

        let discovered = discover_local_schemas(guard.path()).await?;

        assert_eq!(discovered, vec![(file, "schema".to_owned())]);
        Ok(())
    }
}
