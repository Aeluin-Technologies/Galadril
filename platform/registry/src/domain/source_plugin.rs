//! Inert plugin source references for independent operator approval.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};

use super::acquisition::slug;
use super::plugin_manifest::reviewed_sources;
use super::source_schema::valid_sha256;

/// A connector definition in a versioned plugin manifest. It grants no access.
#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SourceContribution {
    /// Connector identifier used by an operator grant.
    pub id: String,
    /// Plain display label with no markup or template syntax.
    pub title: String,
    /// Catalogue component identifier without an endpoint or options.
    pub component: String,
    /// Optional catalogue reference to a source Kamelet.
    pub kamelet: Option<String>,
    /// Identifier of an independently installed acquisition adapter.
    pub adapter: String,
    /// Lowercase SHA-256 of the reviewed adapter bundle.
    pub digest: String,
}

fn label(value: &str) -> bool {
    value.len() <= 96 &&
        value
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphanumeric) &&
        value
            .as_bytes()
            .last()
            .is_some_and(u8::is_ascii_alphanumeric) &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b' ' | b'_' | b'.' | b'-')
        })
}

impl SourceContribution {
    /// Check the inert declaration before matching any operator approval.
    ///
    /// # Errors
    ///
    /// Rejects invalid identifiers, display labels and artifact digests.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            slug(&self.id) &&
                slug(&self.component) &&
                slug(&self.adapter) &&
                self.kamelet.as_deref().is_none_or(slug) &&
                label(&self.title) &&
                valid_sha256(&self.digest),
            "Invalid acquisition source"
        );
        Ok(())
    }
}

/// Read the acquisition inventory of an independently reviewed manifest.
///
/// The caller must verify the exact manifest bytes against operator approval.
/// This projection cannot check packaged files or attest to their deployment.
///
/// # Errors
///
/// Rejects malformed JSON, repeated keys, unsupported manifests and invalid
/// or repeated source declarations.
pub fn contributions(manifest: &[u8]) -> Result<Vec<SourceContribution>> {
    reviewed_sources(manifest)
}

#[cfg(test)]
mod tests {
    use anyhow::Context;
    use serde_json::{Value, json};

    use super::*;

    fn source() -> Value {
        json!({
            "id": "sample_feed", "title": "Sample feed",
            "component": "kafka", "kamelet": "kafka-source",
            "adapter": "sample_reader", "digest": "a".repeat(64)
        })
    }

    fn manifest(items: &[Value]) -> Value {
        json!({
            "schema_version": 1, "id": "sample", "version": "1.0.0",
            "capabilities": [], "bindings": {}, "acquisition_sources": items
        })
    }

    #[test]
    fn refuses_executable_fields_and_unpinned_artifacts() -> Result<()> {
        for (field, invalid) in [
            ("title", "<script>"),
            ("digest", "not-a-digest"),
            ("component", "file:/tmp"),
            ("kamelet", "https://host"),
            ("adapter", "${body}"),
            ("credential", "forbidden"),
            ("route", "direct:feed"),
        ] {
            let mut item = source();
            item.as_object_mut()
                .context("fixture")?
                .insert(field.into(), json!(invalid));
            let altered = manifest(&[item]);
            assert!(contributions(&serde_json::to_vec(&altered)?).is_err());
        }
        Ok(())
    }

    #[test]
    fn rejects_conflicts_and_unreviewable_inventory() -> Result<()> {
        let item = source();
        let repeated = manifest(&[item.clone(), item.clone()]);
        let mut future = manifest(std::slice::from_ref(&item));
        *future.get_mut("schema_version").context("version")? = json!(2);
        for invalid in [repeated, future] {
            assert!(contributions(&serde_json::to_vec(&invalid)?).is_err());
        }
        let text = manifest(&[item]).to_string();
        let duplicate = text.replace(
            r#""adapter":"sample_reader""#,
            r#""adapter":"other","adapter":"sample_reader""#,
        );
        assert!(contributions(duplicate.as_bytes()).is_err());
        Ok(())
    }

    #[test]
    fn references_round_trip_and_reject_inserted_syntax() -> Result<()> {
        for length in 1..=63 {
            let mut item = source();
            *item.get_mut("id").context("id")? = json!("a".repeat(length));
            let original = manifest(std::slice::from_ref(&item));
            let decoded = contributions(&serde_json::to_vec(&original)?)?;
            assert_eq!(serde_json::to_value(decoded)?, json!([item]));
            for bad in [":", "/", "$", " ", "?", "é", "\n"] {
                let id = format!("{}{bad}", "a".repeat(length));
                *item.get_mut("id").context("id")? = json!(id);
                let altered = manifest(std::slice::from_ref(&item));
                assert!(
                    contributions(&serde_json::to_vec(&altered)?).is_err()
                );
            }
        }
        Ok(())
    }
}
