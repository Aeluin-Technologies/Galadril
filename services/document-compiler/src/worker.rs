//! One engine per process prevents native engine globals crossing
//! compilations.
use std::collections::BTreeMap;
use std::io::{Cursor, Read, Seek, SeekFrom, Write};
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_document_compiler::domain::{
    MAX_FRAME, MAX_PDF_BYTES, MAX_PROJECT_BYTES, Rendered, validate_path,
};
use tectonic::driver::{OutputFormat, ProcessingSessionBuilder};
use tectonic::status::NoopStatusBackend;
use tectonic_bundles::Bundle;
use tectonic_bundles::ttb_fs::TTBFsBundle;
use tectonic_io_base::digest::DigestData;
use tectonic_io_base::{
    InputFeatures, InputHandle, InputOrigin, IoProvider, OpenResult,
};
use tectonic_status_base::StatusBackend;

use crate::sandbox_policy::WorkerPaths;

struct SharedInput(Cursor<Arc<[u8]>>);
impl Read for SharedInput {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(buffer)
    }
}
impl InputFeatures for SharedInput {
    fn get_size(&mut self) -> Result<usize> {
        Ok(self.0.get_ref().len())
    }

    fn try_seek(&mut self, position: SeekFrom) -> Result<u64> {
        Ok(self.0.seek(position)?)
    }
}

struct ProjectBundle {
    files: BTreeMap<String, Arc<[u8]>>,
    bundle: Box<dyn Bundle>,
}
impl IoProvider for ProjectBundle {
    fn input_open_name(
        &mut self,
        name: &str,
        status: &mut dyn StatusBackend,
    ) -> OpenResult<InputHandle> {
        if name.starts_with('/') ||
            name.contains('\\') ||
            name.split('/').any(|part| part == "..")
        {
            return OpenResult::NotAvailable;
        }
        if let Some(data) = self.files.get(name) {
            return OpenResult::Ok(InputHandle::new_read_only(
                name,
                SharedInput(Cursor::new(Arc::clone(data))),
                InputOrigin::Other,
            ));
        }
        self.bundle.input_open_name(name, status)
    }
}
impl Bundle for ProjectBundle {
    fn all_files(&self) -> Vec<String> {
        self.files
            .keys()
            .cloned()
            .chain(self.bundle.all_files())
            .collect()
    }

    fn get_digest(&mut self) -> Result<DigestData> {
        self.bundle.get_digest()
    }
}

/// The worker receives no environment credentials, paths, or remote bundle
/// URLs.
///
/// # Errors
///
/// Propagates [`run_with_status`] failures before writing a successful result.
pub fn run() -> Result<()> {
    run_with_status(&mut NoopStatusBackend {})
}

/// Test diagnostics share the exact engine while production suppresses
/// sources.
///
/// # Errors
///
/// Reports sandbox setup, frame decoding, project validation, compilation,
/// and output failures.
pub fn run_with_status(status: &mut dyn StatusBackend) -> Result<()> {
    let paths = WorkerPaths::from_environment()?;
    crate::kernel::restrict_engine(&paths)?;

    let project = WorkerProject::read(std::io::stdin().lock())?;
    let pdf = project.render_pdf(&paths, status)?;
    std::io::stdout().write_all(&pdf).map_err(Into::into)
}

struct WorkerProject {
    entrypoint: Vec<u8>,
    assets: BTreeMap<String, Arc<[u8]>>,
}

impl WorkerProject {
    fn read(input: impl Read) -> Result<Self> {
        let project: Rendered = {
            let mut frame = Vec::new();
            input.take((MAX_FRAME + 1) as u64).read_to_end(&mut frame)?;
            ensure!(frame.len() <= MAX_FRAME, "Worker input exceeds limit");
            serde_json::from_slice(&frame)?
        };

        ensure!(
            project.assets.len() <= 63 &&
                project.entrypoint.len() <= MAX_PROJECT_BYTES,
            "Invalid worker project"
        );
        let mut total = project.entrypoint.len();
        let mut assets = BTreeMap::new();
        for asset in project.assets {
            validate_path(&asset.path)?;
            total = total.saturating_add(asset.data.len());
            ensure!(
                total <= MAX_PROJECT_BYTES &&
                    assets
                        .insert(asset.path, Arc::from(asset.data))
                        .is_none(),
                "Invalid worker assets"
            );
        }
        Ok(Self {
            entrypoint: project.entrypoint,
            assets,
        })
    }

    fn render_pdf(
        self,
        paths: &WorkerPaths,
        status: &mut dyn StatusBackend,
    ) -> Result<Vec<u8>> {
        let bundle = ProjectBundle {
            files: self.assets,
            bundle: Box::new(TTBFsBundle::new(std::fs::File::open(
                &paths.bundle,
            )?)?),
        };
        let mut builder = ProcessingSessionBuilder::default();
        builder
            .bundle(Box::new(bundle))
            .primary_input_buffer(&self.entrypoint)
            .tex_input_name("main.tex")
            .format_name("latex")
            .filesystem_root(&paths.workspace)
            .format_cache_path(&paths.formats)
            .output_format(OutputFormat::Pdf)
            .do_not_write_output_files()
            .shell_escape_disabled()
            .print_stdout(false)
            .reruns(2)
            .build_date(std::time::UNIX_EPOCH);
        builder
            .hide(&paths.bundle)
            .hide(paths.runtime.join("compiler-worker"));
        let mut session = builder.create(status)?;
        session.run(status)?;

        let pdf = session
            .into_file_data()
            .remove("main.pdf")
            .context("Missing PDF output")?;
        ensure!(
            pdf.data.len() <= MAX_PDF_BYTES && pdf.data.starts_with(b"%PDF-"),
            "Invalid PDF output"
        );
        Ok(pdf.data)
    }
}

/// Installs only public runtime files; the init container mounts no service
/// secrets.
///
/// # Errors
///
/// Rejects malformed or mismatched bundle digests and conflicting runtime
/// files. Propagates read and installation failures.
pub fn install_rootfs(target: &std::path::Path) -> Result<()> {
    let expected = match std::env::var("DOCUMENT_COMPILER_BUNDLE_SHA256") {
        Ok(value) => value,
        Err(std::env::VarError::NotPresent) => {
            std::fs::read_to_string("/bundle-source/bundle.sha256")?
                .trim()
                .to_owned()
        },
        Err(error) => return Err(error.into()),
    };
    galadril_document_compiler::domain::validate_id(&expected, 64)?;
    ensure!(
        runtime_digest(std::path::Path::new("/bundle-source/bundle.ttb"))?
            .to_string() ==
            expected,
        "Offline bundle digest mismatch"
    );
    std::fs::create_dir_all(target)?;
    for directory in ["lib", "lib64", "usr/lib"] {
        let source = std::path::Path::new("/").join(directory);
        if source.try_exists()? {
            copy_runtime(&source, &target.join(directory))?;
        }
    }
    copy_runtime(&std::env::current_exe()?, &target.join("compiler-worker"))?;
    copy_runtime(
        std::path::Path::new("/bundle-source/bundle.ttb"),
        &target.join("bundle.ttb"),
    )?;
    Ok(())
}

fn copy_runtime(
    source: &std::path::Path,
    destination: &std::path::Path,
) -> Result<()> {
    let metadata = std::fs::symlink_metadata(source)?;
    match std::fs::symlink_metadata(destination) {
        Ok(existing) if metadata.file_type().is_symlink() => {
            ensure!(
                existing.file_type().is_symlink() &&
                    std::fs::read_link(source)? ==
                        std::fs::read_link(destination)?,
                "Public runtime link changed; recreate its volume"
            );
            return Ok(());
        },
        Ok(existing) if metadata.is_file() => {
            ensure!(
                existing.is_file() &&
                    !existing.file_type().is_symlink() &&
                    runtime_digest(source)? == runtime_digest(destination)?,
                "Public runtime file changed; recreate its volume"
            );
            return Ok(());
        },
        Ok(existing) => ensure!(
            existing.is_dir() && !existing.file_type().is_symlink(),
            "Public runtime directory changed"
        ),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {},
        Err(error) => return Err(error.into()),
    }
    if metadata.file_type().is_symlink() {
        let target = std::fs::read_link(source)?;
        if let Some(parent) = destination.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::os::unix::fs::symlink(target, destination)?;
    } else if metadata.is_dir() {
        std::fs::create_dir_all(destination)?;
        for entry in std::fs::read_dir(source)? {
            let entry = entry?;
            copy_runtime(&entry.path(), &destination.join(entry.file_name()))?;
        }
    } else if metadata.is_file() {
        if let Some(parent) = destination.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::copy(source, destination)?;
    } else {
        anyhow::bail!("Unsupported runtime file type");
    }
    Ok(())
}

/// Existing public volumes must match instead of overwriting read-only files.
fn runtime_digest(path: &std::path::Path) -> Result<DigestData> {
    use tectonic_io_base::digest::{Digest, DigestComputer};
    let mut file = std::fs::File::open(path)?;
    ensure!(
        file.metadata()?.len() <= 2 * 1024 * 1024 * 1024,
        "Public runtime file exceeds limit"
    );
    let mut digest = DigestComputer::new();
    let mut buffer = [0_u8; 65536];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        digest.update(buffer.get(..count).context("Invalid runtime read")?);
    }
    Ok(DigestData::from(digest))
}

/// Readiness validates the exact kernel restrictions in a disposable process.
///
/// # Errors
///
/// Fails when worker paths or kernel restrictions cannot be established, or
/// when the readiness signal cannot be written.
pub fn probe() -> Result<()> {
    let paths = crate::sandbox_policy::WorkerPaths::from_environment()?;
    crate::kernel::restrict_engine(&paths)?;
    std::io::stdout().write_all(b"ready\n")?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use galadril_document_compiler::domain::Asset;
    use tectonic_bundles::dir::DirBundle;

    use super::*;

    #[test]
    fn oversized_frame_is_rejected_before_decoding() -> Result<()> {
        let oversized = std::io::repeat(b'x').take((MAX_FRAME + 1) as u64);

        let error = WorkerProject::read(oversized)
            .err()
            .context("Oversized worker frame was accepted")?;
        assert_eq!(error.to_string(), "Worker input exceeds limit");
        Ok(())
    }

    #[test]
    fn repeated_assets_are_rejected_before_starting_the_engine() -> Result<()>
    {
        let frame = serde_json::to_vec(&Rendered {
            entrypoint: b"fixture".to_vec(),
            assets: vec![
                Asset {
                    path: "letter.cls".into(),
                    data: b"first".to_vec(),
                },
                Asset {
                    path: "letter.cls".into(),
                    data: b"second".to_vec(),
                },
            ],
        })?;

        let error = WorkerProject::read(frame.as_slice())
            .err()
            .context("Repeated asset was accepted")?;
        assert_eq!(error.to_string(), "Invalid worker assets");
        Ok(())
    }

    #[test]
    fn renders_a_pdf_from_the_pinned_offline_bundle() -> Result<()> {
        let runtime = tempfile::tempdir()?;
        let workspace = tempfile::tempdir()?;
        let bundle = std::env::var_os("DOCUMENT_COMPILER_TEST_BUNDLE")
            .context("Missing offline test bundle")?;
        std::fs::copy(bundle, runtime.path().join("bundle.ttb"))?;
        std::fs::write(runtime.path().join("compiler-worker"), b"fixture")?;
        let paths = WorkerPaths::new(runtime.path(), workspace.path())?;
        let frame = serde_json::to_vec(&Rendered {
            entrypoint: br"\documentclass{article}\begin{document}Offline fixture\end{document}".to_vec(),
            assets: Vec::new(),
        })?;

        let project = WorkerProject::read(frame.as_slice())?;
        let pdf = project.render_pdf(&paths, &mut NoopStatusBackend {})?;

        assert!(pdf.starts_with(b"%PDF-"));
        assert!(!paths.workspace.join("main.pdf").exists());
        Ok(())
    }

    #[test]
    fn project_assets_take_precedence_and_support_seeking() -> Result<()> {
        let public = tempfile::tempdir()?;
        std::fs::write(public.path().join("letter.cls"), b"public")?;
        let mut bundle = ProjectBundle {
            files: BTreeMap::from([(
                "letter.cls".into(),
                Arc::from(b"project".as_slice()),
            )]),
            bundle: Box::new(DirBundle::new(public.path())),
        };
        let OpenResult::Ok(mut source) =
            bundle.input_open_name("letter.cls", &mut NoopStatusBackend {})
        else {
            anyhow::bail!("Project asset unavailable");
        };

        assert_eq!(source.get_size()?, 7);
        assert_eq!(source.try_seek(SeekFrom::Start(4))?, 4);
        let mut suffix = Vec::new();
        source.read_to_end(&mut suffix)?;
        assert_eq!(suffix, b"ect");
        Ok(())
    }

    #[test]
    fn public_bundle_carries_fallback_assets_and_format_digest() -> Result<()>
    {
        let public = tempfile::tempdir()?;
        let digest = DigestData::of_nothing();
        std::fs::write(public.path().join("SHA256SUM"), digest.to_string())?;
        std::fs::write(public.path().join("letter.cls"), b"public fixture")?;
        let mut bundle = ProjectBundle {
            files: BTreeMap::from([(
                "draft.tex".into(),
                Arc::from(b"draft".as_slice()),
            )]),
            bundle: Box::new(DirBundle::new(public.path())),
        };
        let mut status = NoopStatusBackend {};
        let OpenResult::Ok(mut source) =
            bundle.input_open_name("letter.cls", &mut status)
        else {
            anyhow::bail!("Public bundle asset unavailable");
        };

        let mut content = Vec::new();
        source.read_to_end(&mut content)?;
        assert_eq!(content, b"public fixture");
        let mut names = bundle.all_files();
        names.sort();
        assert_eq!(names, ["SHA256SUM", "draft.tex", "letter.cls"]);
        assert_eq!(bundle.get_digest()?, digest);
        assert!(matches!(
            bundle.input_open_name("unavailable.tex", &mut status),
            OpenResult::NotAvailable
        ));
        Ok(())
    }

    #[test]
    fn public_runtime_copy_is_repeatable_and_preserves_links() -> Result<()> {
        let fixture = tempfile::tempdir()?;
        let source = fixture.path().join("source");
        let destination = fixture.path().join("public");
        std::fs::create_dir(&source)?;
        std::fs::write(source.join("support.dat"), b"fixture data")?;
        std::os::unix::fs::symlink("support.dat", source.join("alias.dat"))?;

        copy_runtime(&source, &destination)?;
        copy_runtime(&source, &destination)?;

        assert_eq!(
            std::fs::read(destination.join("support.dat"))?,
            b"fixture data"
        );
        assert_eq!(
            std::fs::read_link(destination.join("alias.dat"))?,
            std::path::Path::new("support.dat")
        );
        std::fs::write(source.join("support.dat"), b"new fixture data")?;
        assert!(copy_runtime(&source, &destination).is_err());
        assert_eq!(
            std::fs::read(destination.join("support.dat"))?,
            b"fixture data"
        );
        Ok(())
    }
}
