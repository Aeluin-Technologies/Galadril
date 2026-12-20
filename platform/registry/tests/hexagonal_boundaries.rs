//! Guards Registry's inward dependencies.

use std::path::{Path, PathBuf};
use std::{fs, io};

fn inspect(path: &Path, forbidden: &[&str]) -> io::Result<()> {
    for entry in fs::read_dir(path)? {
        let path = entry?.path();
        if path.is_dir() {
            inspect(&path, forbidden)?;
        } else if path.extension().is_some_and(|ext| ext == "rs") {
            let code = fs::read_to_string(&path)?;
            let compact: String =
                code.chars().filter(|ch| !ch.is_whitespace()).collect();
            // reqwest re-exports url::Url. Parsing an OAuth audience uses
            // this value type without constructing an HTTP client.
            let compact = compact.replace("reqwest::Url::parse(", "");
            for dependency in forbidden {
                assert!(
                    !compact.contains(dependency),
                    "{} depends on {dependency}",
                    path.display()
                );
            }
        }
    }

    Ok(())
}

#[test]
fn registry_dependencies_point_inward() -> io::Result<()> {
    let source = if let (Ok(root), Ok(workspace)) = (
        std::env::var("TEST_SRCDIR"),
        std::env::var("TEST_WORKSPACE"),
    ) {
        PathBuf::from(root)
            .join(workspace)
            .join("platform/registry/src")
    } else {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("src")
    };
    let infrastructure = [
        "crate::adapters",
        "crate::grpc",
        "crate::proto",
        "crate::storage",
        "crate::deployment_file",
        "aws_sdk_s3",
        "moka::",
        "reqwest::",
        "tonic::",
        "RemoteStore",
        "RemoteArchive",
        ".gguf",
        ".safetensors",
        "onnx/model_quantized.onnx",
    ];
    for layer in ["application", "domain"] {
        inspect(&source.join(layer), &infrastructure)?;
    }
    inspect(
        &source.join("domain"),
        &[
            "crate::application",
            "crate::gol_service",
            "tokio::",
            "chrono::",
        ],
    )
}
