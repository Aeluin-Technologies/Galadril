//! Filesystem-safe components of keys fetched from the raw bucket.

use anyhow::{Result, bail};

/// Checks the accepted alphabet and size of one object key component.
///
/// The caller retains the original key for exact storage and admission checks.
pub(crate) fn validate_component(
    input: &str,
    max_len: usize,
    strict: bool,
) -> Result<()> {
    let trimmed = input.trim();

    if trimmed.is_empty() {
        bail!("component is empty");
    }
    if trimmed.len() > max_len {
        bail!("component exceeds maximum allowed length");
    }

    if strict {
        if !trimmed
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        {
            bail!("strict component contains invalid characters");
        }
    } else {
        if trimmed.starts_with('.') || trimmed.ends_with('.') {
            bail!("object name cannot start or end with a dot");
        }
        if !trimmed.bytes().all(|b| {
            b.is_ascii_alphanumeric() || b == b'_' || b == b'-' || b == b'.'
        }) {
            bail!("object name contains invalid characters");
        }
    }

    const RESERVED: [&str; 22] = [
        "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5",
        "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4",
        "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    ];
    if RESERVED
        .iter()
        .any(|name| trimmed.eq_ignore_ascii_case(name))
    {
        bail!("component uses a reserved OS name");
    }

    if !sanitize_filename::is_sanitized(trimmed) {
        bail!("component failed secondary sanitization checks");
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_invalid_and_reserved_components_without_changing_valid_inputs()
    {
        for name in [
            "../x",
            "a/b",
            r"a\b",
            "..",
            ".",
            "file\0name.bin",
            ".hidden",
            "file.",
            "nUl",
        ] {
            assert!(validate_component(name, 256, false).is_err(), "{name:?}");
        }
        assert!(validate_component("cOn", 64, true).is_err());
        assert!(validate_component("tenant_name-1", 64, true).is_ok());
        assert!(validate_component("file.bin", 256, false).is_ok());
        assert!(validate_component(&"a".repeat(255), 256, false).is_ok());
        assert!(validate_component(&"a".repeat(256), 256, false).is_err());
    }
}
