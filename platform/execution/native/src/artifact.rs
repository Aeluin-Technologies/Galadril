//! Byte verification for a provisioned, single-executable OCI artifact.

use std::fs::File;
use std::io::Read;
use std::os::fd::AsFd;
use std::path::Path;

use anyhow::{Result, ensure};
use nix::fcntl::{OFlag, open, openat};
use nix::sys::stat::Mode;
use serde::Deserialize;
use sha2::{Digest, Sha256};

const MANIFEST: &str = "application/vnd.oci.image.manifest.v1+json";
const ARTIFACT: &str = "application/vnd.galadril.plugin.executable.v1";
const ELF: &str = "application/vnd.galadril.plugin.elf.v1";
const EMPTY: &str = "application/vnd.oci.empty.v1+json";
const MAX_MANIFEST: u64 = 64 * 1024;
const MAX_EXECUTABLE: u64 = 32 * 1024 * 1024;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Descriptor {
    media_type: String,
    digest: String,
    size: u64,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Manifest {
    schema_version: u32,
    media_type: String,
    artifact_type: String,
    config: Descriptor,
    layers: [Descriptor; 1],
}

/// Accept only canonical SHA-256 names with no path separators.
fn validated_digest(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Read a bounded regular file relative to the pinned blob directory.
fn verified_blob(
    dir: impl AsFd,
    digest: &str,
    max_bytes: u64,
) -> Result<Vec<u8>> {
    ensure!(validated_digest(digest), "Invalid artifact digest");
    let blob = File::from(openat(
        dir,
        digest,
        OFlag::O_RDONLY |
            OFlag::O_NOFOLLOW |
            OFlag::O_CLOEXEC |
            OFlag::O_NONBLOCK,
        Mode::empty(),
    )?);
    ensure!(blob.metadata()?.is_file(), "Blob must be a regular file");
    let mut bytes = Vec::new();
    blob.take(max_bytes + 1).read_to_end(&mut bytes)?;
    ensure!(
        u64::try_from(bytes.len())? <= max_bytes &&
            format!("{:x}", Sha256::digest(&bytes)) == digest,
        "Artifact digest or size mismatch"
    );
    Ok(bytes)
}

/// Require exact descriptor size, digest and media type for this layer.
fn descriptor_bytes(
    dir: impl AsFd,
    descriptor: &Descriptor,
    expected_media_type: &str,
    limit: u64,
) -> Result<Vec<u8>> {
    ensure!(
        descriptor.media_type == expected_media_type &&
            descriptor.size <= limit,
        "Unsupported artifact descriptor"
    );
    let digest = descriptor
        .digest
        .strip_prefix("sha256:")
        .filter(|value| validated_digest(value))
        .ok_or_else(|| anyhow::anyhow!("Invalid descriptor digest"))?;
    let bytes = verified_blob(dir, digest, descriptor.size)?;
    ensure!(
        u64::try_from(bytes.len())? == descriptor.size,
        "Blob size mismatch"
    );
    Ok(bytes)
}

/// Extract a fixed-width ELF field without overflow or unchecked indexing.
fn bytes_at<const N: usize>(data: &[u8], offset: usize) -> Result<[u8; N]> {
    let end = offset
        .checked_add(N)
        .ok_or_else(|| anyhow::anyhow!("Invalid ELF offset"))?;
    data.get(offset..end)
        .and_then(|bytes| bytes.try_into().ok())
        .ok_or_else(|| anyhow::anyhow!("Truncated ELF header"))
}

/// Reject foreign architectures, interpreters and invalid segment ranges.
fn verify_elf(data: &[u8]) -> Result<()> {
    // An interpreter would let the kernel load executable bytes outside the
    // sealed blob.
    let machine = match std::env::consts::ARCH {
        "x86_64" => 62,
        "aarch64" => 183,
        _ => anyhow::bail!("Unsupported plugin architecture"),
    };
    ensure!(
        data.starts_with(b"\x7fELF\x02\x01\x01") &&
            matches!(u16::from_le_bytes(bytes_at(data, 16)?), 2 | 3) &&
            u16::from_le_bytes(bytes_at(data, 18)?) == machine,
        "Expected native ELF64 executable"
    );
    let table = usize::try_from(u64::from_le_bytes(bytes_at(data, 32)?))?;
    let entry_size = usize::from(u16::from_le_bytes(bytes_at(data, 54)?));
    let entry_count = usize::from(u16::from_le_bytes(bytes_at(data, 56)?));
    ensure!(
        table >= 64 && (1..=128).contains(&entry_count) && entry_size == 56,
        "Invalid ELF headers"
    );
    let end = table
        .checked_add(entry_size * entry_count)
        .ok_or_else(|| anyhow::anyhow!("Invalid ELF table"))?;
    let headers = data
        .get(table..end)
        .ok_or_else(|| anyhow::anyhow!("Truncated ELF table"))?;
    let mut loadable = false;
    for header in headers.chunks_exact(entry_size) {
        let kind = u32::from_le_bytes(bytes_at(header, 0)?);
        ensure!(kind != 3, "ELF interpreter forbidden");
        if kind == 1 {
            let offset = u64::from_le_bytes(bytes_at(header, 8)?);
            let size = u64::from_le_bytes(bytes_at(header, 32)?);
            let memory = u64::from_le_bytes(bytes_at(header, 40)?);
            ensure!(
                size <= memory &&
                    offset
                        .checked_add(size)
                        .is_some_and(|end| usize::try_from(end)
                            .is_ok_and(|n| n <= data.len())),
                "Invalid ELF segment"
            );
            loadable |= size > 0;
        }
    }
    ensure!(loadable, "Missing loadable segment");
    Ok(())
}

/// Resolve exactly one approved executable through the held OCI directory.
pub(super) fn verified_executable(
    layout: &Path,
    digest: &str,
) -> Result<Vec<u8>> {
    ensure!(layout.is_absolute(), "Artifact layout must be absolute");
    let flags = OFlag::O_RDONLY |
        OFlag::O_NOFOLLOW |
        OFlag::O_DIRECTORY |
        OFlag::O_CLOEXEC;
    let layout = open(layout, flags, Mode::empty())?;
    let blobs = openat(&layout, "blobs", flags, Mode::empty())?;
    let dir = openat(&blobs, "sha256", flags, Mode::empty())?;
    let bytes = verified_blob(&dir, digest, MAX_MANIFEST)?;
    let manifest: Manifest = serde_json::from_slice(&bytes)?;
    ensure!(
        manifest.schema_version == 2 &&
            manifest.media_type == MANIFEST &&
            manifest.artifact_type == ARTIFACT,
        "Unsupported OCI artifact type"
    );
    ensure!(
        descriptor_bytes(&dir, &manifest.config, EMPTY, 2)? == b"{}",
        "Expected empty OCI artifact config"
    );
    let [layer] = manifest.layers;
    let bytes = descriptor_bytes(&dir, &layer, ELF, MAX_EXECUTABLE)?;
    verify_elf(&bytes)?;
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bounded_elf_mutations_never_accept_an_interpreter_or_truncation() {
        let mut bytes = vec![0_u8; 120];
        for (start, field) in [
            (0, b"\x7fELF\x02\x01\x01".as_slice()),
            (16, &[2]),
            (
                18,
                &[if cfg!(target_arch = "x86_64") {
                    62
                } else {
                    183
                }],
            ),
            (32, &[64]),
            (54, &[56]),
            (56, &[1]),
            (64, &[1]),
            (96, &[120]),
            (104, &[120]),
        ] {
            for (dest, value) in bytes.iter_mut().skip(start).zip(field) {
                *dest = *value;
            }
        }
        assert!(verify_elf(&bytes).is_ok());
        for len in 0..bytes.len() {
            assert!(bytes.get(..len).is_some_and(|s| verify_elf(s).is_err()));
        }
        for kind in 0_u8..=255 {
            if let Some(value) = bytes.get_mut(64) {
                *value = kind;
            }
            assert_eq!(verify_elf(&bytes).is_ok(), kind == 1);
        }
        if let Some(value) = bytes.get_mut(64) {
            *value = 1;
        }
        for offset in 32..40 {
            for value in 1_u8..=255 {
                let mut candidate = bytes.clone();
                if let Some(byte) = candidate.get_mut(offset) {
                    *byte = value;
                }
                if offset != 32 || value != 64 {
                    assert!(verify_elf(&candidate).is_err());
                }
            }
        }
    }
}
