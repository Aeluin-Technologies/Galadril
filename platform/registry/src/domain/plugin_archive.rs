//! Bounded ZIP validation for inert plugin submissions.

use std::collections::{BTreeMap, BTreeSet};
use std::io::{Cursor, Read};

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use zip::read::ZipFile;
use zip::{CompressionMethod, ZipArchive};

use crate::domain::ontology_binding::OntologyBinding;
use crate::domain::plugin_manifest::{valid_path, validate_manifest};

pub(crate) const MAX_ARCHIVE_BYTES: usize = 512 * 1024;
const MAX_ENTRIES: usize = 64;
const MAX_EXPANDED_BYTES: usize = 2 * 1024 * 1024;
const MAX_EXPANSION_RATIO: usize = 64;
const MANIFEST: &str = "plugin.json";
const ZIP_EOCD_BYTES: usize = 22;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PluginArchiveReceipt {
    pub(crate) plugin_id: String,
    pub(crate) version: String,
    pub(crate) sha256: String,
    pub(crate) files: Vec<String>,
    #[serde(default)]
    pub(crate) capabilities: BTreeSet<String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(super) scientific_anchors: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(super) external_contexts: BTreeMap<String, OntologyBinding>,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PluginArchiveRecord {
    pub(crate) receipt: PluginArchiveReceipt,
    pub(crate) actor: String,
    pub(crate) compressed_bytes: usize,
    // Payload is staged separately. Ordinary tenant loads never fetch it.
    #[serde(skip)]
    pub(crate) payload: Vec<u8>,
}

impl std::fmt::Debug for PluginArchiveRecord {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter
            .debug_struct("PluginArchiveRecord")
            .field("sha256", &self.receipt.sha256)
            .field("compressed_bytes", &self.compressed_bytes)
            .finish_non_exhaustive()
    }
}

impl PluginArchiveReceipt {
    /// Validate every entry in memory and return its inert submission
    /// identity.
    pub(crate) fn inspect(bytes: &[u8]) -> Result<Self> {
        let (entry_count, central_start, central_end) = archive_layout(bytes)?;
        let mut archive = ZipArchive::new(Cursor::new(bytes))?;
        ensure!(
            archive.len() == entry_count && archive.offset() == 0,
            "Invalid or repeated ZIP entries"
        );
        let mut inventory = ArchiveInventory::default();
        let mut central_cursor = central_start;
        let mut expanded = 0usize;
        for index in 0..entry_count {
            let mut file = archive.by_index(index)?;
            central_cursor = inventory.read_entry(
                bytes,
                &mut file,
                central_cursor,
                &mut expanded,
            )?;
        }
        inventory.verify_layout(central_start, central_cursor, central_end)?;

        let manifest_text = inventory
            .files
            .get(MANIFEST)
            .context("Missing root plugin manifest")?;
        let manifest = validate_manifest(manifest_text, &inventory.files)?;
        Ok(Self {
            plugin_id: manifest.plugin_id,
            version: manifest.version,
            capabilities: manifest.capabilities,
            scientific_anchors: manifest.scientific_anchors,
            external_contexts: manifest.external_contexts,
            sha256: format!("{:x}", Sha256::digest(bytes)),
            files: inventory.files.into_keys().collect(),
        })
    }
}

#[derive(Default)]
struct ArchiveInventory {
    files: BTreeMap<String, String>,
    directories: BTreeSet<String>,
    identities: BTreeSet<String>,
    local_ranges: Vec<(usize, usize)>,
}

impl ArchiveInventory {
    fn read_entry<R: Read>(
        &mut self,
        bytes: &[u8],
        file: &mut ZipFile<'_, R>,
        central_cursor: usize,
        expanded: &mut usize,
    ) -> Result<usize> {
        let raw_name = file.name_raw();
        let directory = file.is_dir();
        let (start, end, next_central) =
            entry_layout(bytes, file, central_cursor)?;
        let name = std::str::from_utf8(raw_name)?;
        let canonical_name = if directory {
            name.strip_suffix('/').context("Invalid ZIP directory")?
        } else {
            name
        };
        ensure!(
            valid_path(canonical_name) &&
                self.identities.insert(canonical_name.to_ascii_lowercase()) &&
                file.enclosed_name().is_some() &&
                !file.is_symlink() &&
                !file.encrypted() &&
                file.unix_mode()
                    .is_none_or(|mode| valid_mode(mode, directory)),
            "Unsafe or repeated ZIP entry"
        );
        let name = canonical_name.to_owned();
        self.local_ranges.push((start, end));
        let size = usize::try_from(file.size())?;
        let compressed = usize::try_from(file.compressed_size())?;
        ensure!(
            size <= MAX_ARCHIVE_BYTES &&
                size <= compressed.saturating_mul(MAX_EXPANSION_RATIO),
            "ZIP entry exceeds its expansion limit"
        );
        *expanded = expanded
            .checked_add(size)
            .filter(|total| *total <= MAX_EXPANDED_BYTES)
            .context("ZIP exceeds its expansion limit")?;
        if directory {
            ensure!(
                size == 0 && compressed == 0 && file.crc32() == 0,
                "Nonempty ZIP directory"
            );
            self.directories.insert(name);
            return Ok(next_central);
        }
        ensure!(
            size > 0 &&
                matches!(
                    name.rsplit_once('.').map(|(_, suffix)| suffix),
                    Some("json" | "avsc" | "gol" | "md")
                ),
            "Unsupported plugin resource type"
        );
        let mut payload = Vec::with_capacity(size);
        file.take(u64::try_from(size)?.saturating_add(1))
            .read_to_end(&mut payload)?;
        ensure!(
            payload.len() == size,
            "ZIP entry size does not match its header"
        );
        let text = String::from_utf8(payload)
            .context("Plugin resource is not UTF-8 data")?;
        ensure!(
            !text.trim_start().starts_with("#!") &&
                !text
                    .chars()
                    .any(|ch| ch.is_control() &&
                        !matches!(ch, '\n' | '\r' | '\t')),
            "Invalid plugin resource text"
        );
        self.files.insert(name, text);
        Ok(next_central)
    }

    fn verify_layout(
        &mut self,
        local_end: usize,
        central_cursor: usize,
        central_end: usize,
    ) -> Result<()> {
        self.local_ranges.sort_unstable();
        let mut cursor = 0;
        for &(start, end) in &self.local_ranges {
            ensure!(
                start == cursor && end <= local_end,
                "Overlapping or hidden ZIP entries"
            );
            cursor = end;
        }
        ensure!(
            cursor == local_end && central_cursor == central_end,
            "Unaccounted ZIP data"
        );
        let paths = self
            .files
            .keys()
            .map(|path| (path, false))
            .chain(self.directories.iter().map(|path| (path, true)));
        let mut nodes = BTreeMap::new();
        for (path, directory) in paths {
            let mut rest = path.as_str();
            reserve_node(&mut nodes, rest, directory)?;
            while let Some((parent, _)) = rest.rsplit_once('/') {
                reserve_node(&mut nodes, parent, true)?;
                rest = parent;
            }
        }
        Ok(())
    }
}

fn reserve_node<'a>(
    nodes: &mut BTreeMap<String, (&'a str, bool)>,
    path: &'a str,
    directory: bool,
) -> Result<()> {
    let node = (path, directory);
    ensure!(
        *nodes.entry(path.to_ascii_lowercase()).or_insert(node) == node,
        "ZIP entry has an ambiguous path or type"
    );
    Ok(())
}

fn archive_layout(bytes: &[u8]) -> Result<(usize, usize, usize)> {
    ensure!(
        (ZIP_EOCD_BYTES..=MAX_ARCHIVE_BYTES).contains(&bytes.len()),
        "Invalid ZIP size"
    );
    let end = bytes.len() - ZIP_EOCD_BYTES;
    let footer = span(bytes, end, ZIP_EOCD_BYTES)?;
    let entries = usize::from(short(footer, 10)?);
    ensure!(
        footer.starts_with(b"PK\x05\x06") &&
            short(footer, 4)? == 0 &&
            short(footer, 6)? == 0 &&
            usize::from(short(footer, 8)?) == entries &&
            short(footer, 20)? == 0 &&
            (1..=MAX_ENTRIES).contains(&entries),
        "Invalid ZIP directory"
    );
    let start = long(footer, 16)?;
    ensure!(
        start.checked_add(long(footer, 12)?) == Some(end),
        "Invalid ZIP directory bounds"
    );
    Ok((entries, start, end))
}

fn entry_layout<R: Read>(
    bytes: &[u8],
    file: &ZipFile<'_, R>,
    central_cursor: usize,
) -> Result<(usize, usize, usize)> {
    let central = usize::try_from(file.central_header_start())?;
    let local = usize::try_from(file.header_start())?;
    let c = span(bytes, central, 46)?;
    let l = span(bytes, local, 30)?;
    let name = file.name_raw();
    let c_name = usize::from(short(c, 28)?);
    let l_name = usize::from(short(l, 26)?);
    let c_extra = usize::from(short(c, 30)?);
    let l_extra = usize::from(short(l, 28)?);
    let flags = short(c, 8)?;
    let compressed = long(c, 20)?;
    let allowed_flags = match file.compression() {
        CompressionMethod::Stored => 0x0800,
        CompressionMethod::Deflated => 0x0806,
        _ => anyhow::bail!("Unsupported ZIP compression method"),
    };
    ensure!(
        central == central_cursor &&
            c.starts_with(b"PK\x01\x02") &&
            l.starts_with(b"PK\x03\x04") &&
            short(c, 6)? == short(l, 4)? &&
            flags & !allowed_flags == 0 &&
            flags == short(l, 6)? &&
            span(c, 10, 18)? == span(l, 8, 18)? &&
            u64::try_from(compressed)? == file.compressed_size() &&
            u64::try_from(long(c, 24)?)? == file.size() &&
            matches!(c.get(5), Some(0 | 3 | 10 | 19)) &&
            valid_attributes(short(c, 38)?, file.is_dir()) &&
            c_name == name.len() &&
            l_name == name.len() &&
            short(c, 32)? == 0 &&
            short(c, 34)? == 0 &&
            long(c, 42)? == local &&
            span(bytes, central + 46, c_name)? == name &&
            span(bytes, local + 30, l_name)? == name &&
            valid_extras(span(bytes, central + 46 + c_name, c_extra)?) &&
            valid_extras(span(bytes, local + 30 + l_name, l_extra)?),
        "Incompatible ZIP local and central headers"
    );
    let data = local + 30 + l_name + l_extra;
    let end = data
        .checked_add(compressed)
        .context("ZIP data bounds overflow")?;
    ensure!(
        file.data_start() == Some(u64::try_from(data)?) && end <= bytes.len(),
        "Invalid ZIP data bounds"
    );
    Ok((local, end, central + 46 + c_name + c_extra))
}

fn valid_extras(mut bytes: &[u8]) -> bool {
    if bytes.len() > 128 {
        return false;
    }
    let mut ids = BTreeSet::new();
    while let [a, b, c, d, rest @ ..] = bytes {
        let id = u16::from_le_bytes([*a, *b]);
        let size = usize::from(u16::from_le_bytes([*c, *d]));
        if !matches!(id, 0x5455 | 0x7875 | 0x000a) || !ids.insert(id) {
            return false;
        }
        let Some(next) = rest.get(size..) else {
            return false;
        };
        bytes = next;
    }
    bytes.is_empty()
}

fn valid_mode(mode: u32, directory: bool) -> bool {
    let kind = mode & 0o170000;
    let permitted = if directory { 0o040000 } else { 0o100000 };
    (kind == 0 || kind == permitted) &&
        mode & 0o7000 == 0 &&
        (directory || mode & 0o111 == 0)
}

fn valid_attributes(attributes: u16, directory: bool) -> bool {
    // The low attributes may contain DOS read-only, hidden, system, directory
    // and archive flags. Other flags can imply non-regular filesystem objects.
    attributes & !0x37 == 0 && (directory || attributes & 0x10 == 0)
}

fn span(bytes: &[u8], offset: usize, length: usize) -> Result<&[u8]> {
    offset
        .checked_add(length)
        .and_then(|end| bytes.get(offset..end))
        .context("Truncated ZIP header")
}

fn short(bytes: &[u8], offset: usize) -> Result<u16> {
    Ok(u16::from_le_bytes(span(bytes, offset, 2)?.try_into()?))
}

fn long(bytes: &[u8], offset: usize) -> Result<usize> {
    Ok(usize::try_from(u32::from_le_bytes(
        span(bytes, offset, 4)?.try_into()?,
    ))?)
}

#[cfg(test)]
#[path = "../../tests/unit/plugin_archive.rs"]
mod tests;
