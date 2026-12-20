//! Bound the central directory and actual expansion independently. Never
//! extract.

use std::collections::BTreeSet;
use std::io::{Cursor, Read};

use anyhow::{Context, Result, ensure};
use zip::ZipArchive;

const MAX_TOTAL: u64 = 64 * 1024 * 1024;
const MAX_MEMBER: u64 = 25 * 1024 * 1024;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Profile {
    Document,
    Plugin,
}

fn media(name: &str, profile: Profile) -> Result<&'static str> {
    if profile == Profile::Plugin {
        return match name.rsplit_once('.').map(|(_, suffix)| suffix) {
            Some("json" | "avsc") => Ok("application/json"),
            Some("md" | "gol") => Ok("text/plain"),
            _ => anyhow::bail!("Unsupported declarative resource"),
        };
    }
    match name.rsplit_once('.').map(|(_, suffix)| suffix) {
        Some("txt" | "md") => Ok("text/plain"),
        Some("csv") => Ok("text/csv"),
        Some("json") => Ok("application/json"),
        Some("pdf") => Ok("application/pdf"),
        Some("png") => Ok("image/png"),
        Some("jpg" | "jpeg") => Ok("image/jpeg"),
        Some("webp") => Ok("image/webp"),
        _ => anyhow::bail!("Unsupported archive entry"),
    }
}

pub(super) fn check(bytes: &[u8], profile: Profile) -> Result<()> {
    ensure!(bytes.starts_with(b"PK\x03\x04"));
    // Reject prepended data, trailing data, ZIP64, ambiguous duplicates and
    // comments.
    let footer = bytes.last_chunk::<22>().context("No archive footer")?;
    ensure!(footer.starts_with(b"PK\x05\x06") && footer.ends_with(&[0, 0]));
    let count = u16::from_le_bytes(
        footer.get(10..12).context("No count")?.try_into()?,
    );
    ensure!((1..=128).contains(&count));
    if profile == Profile::Plugin {
        ensure!(bytes.len() <= 512 * 1024 && count <= 64);
    }
    let mut archive = ZipArchive::new(Cursor::new(bytes))?;
    ensure!(
        archive.len() == usize::from(count) &&
            archive.offset() == 0 &&
            archive.comment().is_empty() &&
            !archive.has_overlapping_files()?
    );
    let mut names = BTreeSet::new();
    let mut total = 0;
    let mut member = Vec::new();
    for index in 0..archive.len() {
        let file = archive.by_index(index)?;
        let name = std::str::from_utf8(file.name_raw())?;
        let key = name.trim_end_matches('/').to_lowercase();
        ensure!(
            name == file.name() &&
                name.len() <= 256 &&
                !name.contains(['\\', ':']) &&
                !name.chars().any(char::is_control) &&
                key.split('/').all(|part| !part.is_empty() &&
                    !part.starts_with('.') &&
                    part.trim() == part) &&
                names.insert(key.clone()) &&
                file.enclosed_name().is_some() &&
                !file.is_symlink() &&
                !file.encrypted()
        );
        if file.is_dir() {
            ensure!(file.size() == 0);
            continue;
        }
        let mime = media(&key, profile)?;
        let size = file.size();
        ensure!(
            file.is_file() &&
                (1..=MAX_MEMBER).contains(&size) &&
                size <= file.compressed_size().saturating_mul(100)
        );
        total += size;
        ensure!(total <= MAX_TOTAL);
        if profile == Profile::Plugin {
            ensure!(
                size <= 512 * 1024 &&
                    total <= 2 * 1024 * 1024 &&
                    size <= file.compressed_size().saturating_mul(64)
            );
        }
        member.clear();
        file.take(size + 1).read_to_end(&mut member)?;
        ensure!(u64::try_from(member.len())? == size);
        super::check(mime, &member)?;
    }
    ensure!(
        total > 0 &&
            (profile == Profile::Document || names.contains("plugin.json"))
    );
    Ok(())
}
