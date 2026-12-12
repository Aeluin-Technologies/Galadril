//! Deployment settings may select only the mounts approved for that file kind.

use std::path::Path;

use galadril_registry::adapters::deployment_file::DeploymentFile;

#[test]
fn configuration_cannot_select_an_unapproved_file() {
    for path in [
        "/etc/passwd",
        "/etc/gol/../passwd",
        "/run/secrets/gol-effect-key",
    ] {
        assert!(
            DeploymentFile::Authority
                .approved_path(Path::new(path))
                .is_err()
        );
    }
}

#[test]
fn readers_reject_paths_before_opening_them() {
    let forbidden = Path::new("/etc/passwd");
    assert_eq!(
        DeploymentFile::Authority
            .read(forbidden)
            .err()
            .map(|error| error.kind()),
        Some(std::io::ErrorKind::PermissionDenied),
    );
    assert_eq!(
        DeploymentFile::RegistryKey
            .read_key(forbidden)
            .err()
            .map(|error| error.kind()),
        Some(std::io::ErrorKind::PermissionDenied),
    );
}

#[test]
fn approved_mounts_are_bound_to_their_purpose() {
    for (file, path) in [
        (DeploymentFile::Authority, "/etc/gol/gol-authorities.json"),
        (DeploymentFile::Runtime, "/e2e/gol-runtime.json"),
        (
            DeploymentFile::EmbeddingCatalog,
            "/etc/galadril/embedding-profiles.json",
        ),
        (
            DeploymentFile::EmbeddingCatalog,
            "/e2e/embedding-profiles.json",
        ),
        (
            DeploymentFile::RegistryKey,
            "/run/registry-secrets/gateway-key",
        ),
        (
            DeploymentFile::WorkerKey,
            "/run/gol-worker-secrets/worker-key",
        ),
        (
            DeploymentFile::ExecutableCapabilityCatalog,
            "/etc/galadril/executable-capabilities.json",
        ),
        (DeploymentFile::EffectKey, "/run/secrets/gol-effect-key"),
    ] {
        assert_eq!(
            file.approved_path(Path::new(path)).ok(),
            Some(Path::new(path))
        );
    }
}

#[test]
fn executable_catalog_is_scoped_to_approved_configuration_mounts() {
    let catalogue = DeploymentFile::ExecutableCapabilityCatalog;
    assert!(
        catalogue
            .approved_path(Path::new("/e2e/executable-capabilities.json"))
            .is_ok()
    );
    assert!(
        catalogue
            .approved_path(Path::new("/e2e/gol-runtime.json"))
            .is_err()
    );
    assert_eq!(
        catalogue
            .read_key(Path::new("/e2e/executable-capabilities.json"))
            .err()
            .map(|error| error.kind()),
        Some(std::io::ErrorKind::InvalidInput)
    );
}
