//! Validation for Registry tenant, resource, and immutable revision
//! identities.

use anyhow::{Result, ensure};

/// Reports whether a tenant identity is safe for server-side resolution.
pub fn valid_tenant(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 64 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
        })
}

/// Reports whether a caller-supplied opaque revision ID has a safe shape.
pub fn valid_revision(value: &str) -> bool {
    value.len() >= 20 &&
        value.len() <= 128 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')
        })
}

pub(crate) fn validate_identity(
    tenant_id: &str,
    resource_id: &str,
) -> Result<()> {
    ensure!(valid_tenant(tenant_id), "invalid tenant ID");
    ensure!(valid_identity(resource_id), "invalid resource ID");
    Ok(())
}

fn valid_identity(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 128 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b'_' | b'-' | b'.' | b':')
        })
}
