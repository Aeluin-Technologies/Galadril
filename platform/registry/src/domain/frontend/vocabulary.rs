//! Shared constraints for presentation identifiers and public labels.

use std::collections::BTreeSet;

pub(super) fn unique_identifiers<'a>(
    values: impl Iterator<Item = &'a str>,
) -> bool {
    let mut ids = BTreeSet::new();
    values
        .into_iter()
        .all(|id| valid_identifier(id) && ids.insert(id))
}

pub(super) fn valid_identifier(value: &str) -> bool {
    value.len() <= 64 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() ||
                byte.is_ascii_digit() ||
                matches!(byte, b'_' | b'-')
        }) &&
        !matches!(
            value,
            "constructor" |
                "prototype" |
                "activation_revision" |
                "activationrevision" |
                "capability" |
                "capability_id" |
                "capabilityid" |
                "issuer" |
                "operation" |
                "revision" |
                "tenant" |
                "tenant_id" |
                "tenantid" |
                "user" |
                "user_id" |
                "userid" |
                "version"
        )
}

pub(crate) fn plain_text(
    value: &str,
    max_bytes: usize,
    multiline: bool,
) -> bool {
    let lowercase = value.to_ascii_lowercase();
    !value.trim().is_empty() &&
        value.len() <= max_bytes &&
        !value.chars().any(|ch| {
            ch.is_control() && !(multiline && matches!(ch, '\n' | '\r' | '\t'))
        }) &&
        !value.contains(['<', '>']) &&
        (if multiline {
            lowercase.match_indices("://").all(|(index, _)| {
                lowercase
                    .get(..index)
                    .is_some_and(|prefix| prefix.ends_with("https"))
            })
        } else {
            !value.contains("://")
        }) &&
        !lowercase.contains("javascript:") &&
        !lowercase.contains("data:")
}

pub(super) fn valid_label(value: &str, max_bytes: usize) -> bool {
    plain_text(value, max_bytes, false)
}

pub(super) fn optional_label(value: Option<&str>, max_bytes: usize) -> bool {
    value.is_none_or(|value| valid_label(value, max_bytes))
}
