//! Sanitization and S3 key construction for HTTP uploads.

use anyhow::{Result, bail};

const MAX_TENANT_LEN: usize = 64;
const MAX_GROUP_LEN: usize = 64;
const MAX_NAME_LEN: usize = 255;

/// Validated upload components and the associated audit key.
#[derive(Debug)]
pub struct SanitizedUpload<'a> {
    group_id: &'a str,
    object_name: &'a str,
    s3_key: String,
}

impl<'a> SanitizedUpload<'a> {
    pub fn group_id(&self) -> &'a str {
        self.group_id
    }

    pub fn object_name(&self) -> &'a str {
        self.object_name
    }

    pub fn s3_key(&self) -> &str {
        &self.s3_key
    }
}

/// Trims and validates upload components and constructs the tenant-scoped
/// audit key. An absent group selects `default`.
///
/// # Errors
///
/// Returns an error for an empty or oversized component, disallowed
/// characters, a leading or trailing dot in the object name, or a name
/// rejected by the portable-filename checks.
pub fn sanitize_upload_request<'a>(
    tenant_id: &str,
    group_id: Option<&'a str>,
    name: &'a str,
) -> Result<SanitizedUpload<'a>> {
    let tenant_id = sanitize_component(tenant_id, MAX_TENANT_LEN, true)?;
    let group_id = sanitize_upload_group(group_id)?;
    let object_name = sanitize_component(name, MAX_NAME_LEN, false)?;

    let s3_key = format!("{tenant_id}/raw/{group_id}/{object_name}");

    Ok(SanitizedUpload {
        group_id,
        object_name,
        s3_key,
    })
}

/// Trims and validates the destination group before authorization or staging.
/// An absent group selects `default`.
///
/// # Errors
///
/// Returns an error if the supplied group is empty after trimming, exceeds
/// 64 bytes, contains characters other than ASCII letters, digits,
/// underscores, or hyphens, or is a reserved filename.
pub fn sanitize_upload_group(group_id: Option<&str>) -> Result<&str> {
    sanitize_component(group_id.unwrap_or("default"), MAX_GROUP_LEN, true)
}

/// Applies bounded portable-filename rules to one untrusted path component.
fn sanitize_component(
    input: &str,
    max_len: usize,
    strict: bool,
) -> Result<&str> {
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

    let reserved = match trimmed.as_bytes() {
        [_, _, _] => ["CON", "PRN", "AUX", "NUL"]
            .iter()
            .any(|name| trimmed.eq_ignore_ascii_case(name)),
        [prefix @ .., b'1'..=b'9'] if prefix.len() == 3 => {
            prefix.eq_ignore_ascii_case(b"COM") ||
                prefix.eq_ignore_ascii_case(b"LPT")
        },
        _ => false,
    };
    if reserved {
        bail!("component uses a reserved OS name");
    }

    // Windows also reserves some names with extensions. The allowlist and
    // length bounds already cover the platform-independent checks.
    #[cfg(windows)]
    if !sanitize_filename::is_sanitized(trimmed) {
        bail!("component failed secondary sanitization checks");
    }

    Ok(trimmed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sanitize_builds_key() -> anyhow::Result<()> {
        let group = String::from("g1");
        let name = String::from("file.bin");
        let upload = sanitize_upload_request("t1", Some(&group), &name)?;
        assert_eq!(upload.s3_key(), "t1/raw/g1/file.bin");
        assert_eq!(upload.group_id().as_ptr(), group.as_ptr());
        assert_eq!(upload.object_name().as_ptr(), name.as_ptr());
        Ok(())
    }

    #[test]
    fn sanitize_rejects_traversal() {
        assert!(sanitize_upload_request("t1", Some("g1"), "../x").is_err());
        assert!(sanitize_upload_request("t1", Some("g1"), "a/b").is_err());
        assert!(sanitize_upload_request("t1", Some("g1"), r"a\b").is_err());
        assert!(sanitize_upload_request("t1", Some("g1"), "..").is_err());
        assert!(sanitize_upload_request("t1", Some("g1"), ".").is_err());
    }

    #[test]
    fn sanitize_rejects_malicious_os_names() {
        assert!(
            sanitize_upload_request("CON", Some("g1"), "file.bin").is_err()
        );
        assert!(sanitize_upload_request("t1", Some("g1"), "NUL").is_err());
        assert!(
            sanitize_upload_request("t1", Some("cOm9"), "file.bin").is_err()
        );
        assert!(sanitize_upload_request("t1", Some("g1"), "LpT1").is_err());
        assert!(
            sanitize_upload_request("t1", Some("g1"), "file\0name.bin")
                .is_err()
        );
    }

    #[test]
    fn portable_name_length_matches_the_filename_boundary() -> Result<()> {
        let accepted = "a".repeat(255);
        assert_eq!(
            sanitize_upload_request("t1", None, &accepted)?.object_name,
            accepted
        );
        assert!(
            sanitize_upload_request("t1", None, &"a".repeat(256)).is_err()
        );
        Ok(())
    }

    #[test]
    fn sanitize_rejects_unstable_dots() {
        assert!(sanitize_upload_request("t1", Some("g1"), ".hidden").is_err());
        assert!(sanitize_upload_request("t1", Some("g1"), "file.").is_err());
    }

    #[test]
    fn sanitize_defaults_group() -> anyhow::Result<()> {
        let s = sanitize_upload_request("t1", None, "file.bin")?;
        assert_eq!(s.group_id, "default");
        assert_eq!(s.s3_key, "t1/raw/default/file.bin");
        Ok(())
    }
}
