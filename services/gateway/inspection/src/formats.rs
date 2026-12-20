//! Admission profiles for user-controlled documents.

mod archive;
mod pdf;

use std::io::Cursor;

use anyhow::{Context, Result, ensure};
use image::{ImageFormat, ImageReader, Limits};

fn text(bytes: &[u8]) -> Result<&str> {
    let value = std::str::from_utf8(bytes)?;
    ensure!(
        !value.is_empty() &&
            !value
                .chars()
                .any(|c| c.is_control() && !matches!(c, '\n' | '\t' | '\r'))
    );
    let start = value.trim_start_matches('\u{feff}').trim_start();
    ensure!(!["%PDF-", "MZ", "#!"].iter().any(|p| start.starts_with(p)));
    for token in [
        "<html",
        "<script",
        "<svg",
        "<!doctype",
        "<?xml",
        "<iframe",
        "<object",
        "<embed",
    ] {
        ensure!(
            !start
                .as_bytes()
                .windows(token.len())
                .any(|part| part.eq_ignore_ascii_case(token.as_bytes()))
        );
    }
    Ok(value)
}

fn raster(bytes: &[u8], format: ImageFormat) -> Result<()> {
    match format {
        ImageFormat::Png => {
            ensure!(bytes.ends_with(b"\0\0\0\0IEND\xaeB\x60\x82"))
        },
        ImageFormat::Jpeg => ensure!(bytes.ends_with(b"\xff\xd9")),
        ImageFormat::WebP => {
            let length = u32::from_le_bytes(
                bytes.get(4..8).context("No size")?.try_into()?,
            );
            ensure!(
                usize::try_from(length)?.checked_add(8) == Some(bytes.len())
            );
        },
        _ => anyhow::bail!("Unsupported image"),
    }
    ensure!(image::guess_format(bytes)? == format);
    let mut reader = ImageReader::with_format(Cursor::new(bytes), format);
    let mut limits = Limits::default();
    limits.max_image_width = Some(12_000);
    limits.max_image_height = Some(12_000);
    limits.max_alloc = Some(112 * 1024 * 1024);
    reader.limits(limits);
    let decoded = reader.decode()?;
    ensure!((1..=25_000_000).contains(
        &(u64::from(decoded.width()) * u64::from(decoded.height()))
    ));
    Ok(())
}

pub(super) fn check(mime: &str, bytes: &[u8]) -> Result<()> {
    match mime {
        "text/plain" | "text/markdown" => {
            text(bytes)?;
        },
        "text/csv" |
        "text/tab-separated-values" |
        "application/json" |
        "application/x-ndjson" => {
            galadril_structured_ingestion::check(mime, bytes)?;
        },
        "application/pdf" => pdf::check(bytes)?,
        "application/zip" => {
            archive::check(bytes, archive::Profile::Document)?
        },
        "application/vnd.galadril.plugin+zip" => {
            archive::check(bytes, archive::Profile::Plugin)?
        },
        "image/png" => raster(bytes, ImageFormat::Png)?,
        "image/jpeg" => raster(bytes, ImageFormat::Jpeg)?,
        "image/webp" => raster(bytes, ImageFormat::WebP)?,
        _ => anyhow::bail!("No inspection profile"),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;

    #[test]
    fn checks_entire_object_and_never_treats_binary_as_text() -> Result<()> {
        check("text/plain", "Météo à Lyon".as_bytes())?;
        check("text/csv", b"name,amount\nA,-3\n")?;
        check("application/json", br#"{"value":24}"#)?;
        let mut bytes = vec![b'x'; 8200];
        for invalid in [0, 0xff, 0x7f] {
            bytes.push(invalid);
            assert!(check("text/plain", &bytes).is_err());
            bytes.pop();
        }
        for (mime, invalid) in [
            ("text/plain", b"%PDF-1.7\ntrailer".as_slice()),
            ("application/json", b"[] {}"),
            ("text/csv", b"a,b\n1,2,3"),
            ("text/csv", b"account,formula\nx,\" =HYPERLINK(1)\""),
            ("application/pdf", b"%PDF-1.7\n%%EOF"),
            ("image/png", b"\x89PNG\r\n\x1a\n"),
            ("image/jpeg", b"\xff\xd8\xff\xd9"),
            ("image/webp", b"RIFF....WEBP"),
            ("text/html", b"<script>bad()</script>"),
            ("text/plain", b"<svg onload='start()'/>"),
        ] {
            assert!(check(mime, invalid).is_err(), "{mime}");
        }
        Ok(())
    }

    fn zip(entries: &[(&str, &[u8])]) -> Result<Vec<u8>> {
        use std::io::{Cursor, Write};
        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        for (name, data) in entries {
            writer
                .start_file(*name, zip::write::SimpleFileOptions::default())?;
            writer.write_all(data)?;
        }
        Ok(writer.finish()?.into_inner())
    }

    #[test]
    fn administrative_packages_have_a_distinct_declarative_profile()
    -> Result<()> {
        let media = "application/vnd.galadril.plugin+zip";
        let package = zip(&[
            ("plugin.json", br#"{"id":"demo"}"#),
            ("types/record.avsc", br#"{"name":"record"}"#),
            ("contract.gol", b"ontology demo {}"),
        ])?;
        check(media, &package)?;
        assert!(check("application/zip", &package).is_err());
        for (name, bytes) in [
            ("plugin.json", b"{".as_slice()),
            ("contract.gol", b"#! /bin/sh"),
            ("script.py", b"pass"),
            ("README.md", b"<script>hidden</script>"),
        ] {
            assert!(check(media, &zip(&[(name, bytes)])?).is_err());
        }
        Ok(())
    }

    #[test]
    fn limits_expansion_and_checks_entries_without_extracting() -> Result<()> {
        let archive = zip(&[("a/readme.txt", b"ok")])?;
        check("application/zip", &archive)?;
        for name in [
            "../escape.txt",
            "/abs.txt",
            "a\\escape.txt",
            "start.exe",
            "wrong.pdf",
        ] {
            assert!(
                check("application/zip", &zip(&[(name, b"hello")])?).is_err()
            );
        }
        let nested = zip(&[("inner.zip", &archive)])?;
        assert!(check("application/zip", &nested).is_err());
        let high_ratio = zip(&[("a.txt", &vec![b'a'; 128 * 1024])])?;
        assert!(check("application/zip", &high_ratio).is_err());
        Ok(())
    }
}
