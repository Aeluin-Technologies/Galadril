//! Operator-approved executable bindings for proposal-producing algorithms.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

const MAX_CATALOG_BYTES: usize = 256 * 1024;
const MAX_CAPABILITIES: usize = 256;

/// Approved artifacts and result projections installed by the Registry host.
///
/// Tenant definitions can reference these bindings. Only deployment
/// configuration can populate this catalog.
#[derive(Default)]
pub struct ExecutableCapabilityCatalog {
    approvals: BTreeMap<String, BTreeMap<String, CapabilityBinding>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CatalogDocument {
    capabilities: Vec<Approval>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approval {
    capability_id: String,
    capability_version: String,
    capability_binding: CapabilityBinding,
}

#[derive(Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct CapabilityBinding {
    artifact_sha256: String,
    projection_version: u8,
    input_path: String,
    output_key: String,
}

fn field_name(name: &str) -> bool {
    name.len() <= 64 &&
        name.as_bytes().first().is_some_and(u8::is_ascii_alphabetic) &&
        name.bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}

impl CapabilityBinding {
    fn validate(&self) -> Result<()> {
        ensure!(
            self.artifact_sha256.len() == 64 &&
                self.artifact_sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() ||
                        (b'a'..=b'f').contains(&byte)),
            "Invalid executable artifact digest"
        );
        let mut path = self.input_path.split('.');
        let permitted = match path.next() {
            Some("data") => true,
            Some("record") => {
                path.next() == Some("raw_payload") &&
                    path.next().is_some_and(field_name)
            },
            _ => false,
        };
        ensure!(
            self.projection_version == 1 &&
                self.input_path.split('.').count() <= 8 &&
                permitted &&
                path.all(field_name) &&
                field_name(&self.output_key),
            "Invalid executable proposal projection"
        );
        Ok(())
    }
}

impl ExecutableCapabilityCatalog {
    /// Parses the deployment's bounded, explicit executable approvals.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid document, repeated approval, or an
    /// invalid identity, artifact digest, or projection.
    pub fn parse(bytes: &[u8]) -> Result<Self> {
        ensure!(
            bytes.len() <= MAX_CATALOG_BYTES,
            "Executable capability catalog exceeds size limit"
        );
        let document: CatalogDocument = serde_json::from_slice(bytes)
            .context("Invalid executable capability catalog")?;
        ensure!(
            document.capabilities.len() <= MAX_CAPABILITIES,
            "Executable capability catalog exceeds approval limit"
        );
        let mut catalog = Self::default();
        for entry in document.capabilities {
            ensure!(
                entry.capability_id.len() <= 192 &&
                    entry.capability_id.split('.').count() >= 2 &&
                    entry.capability_id.split('.').all(|segment| {
                        segment
                            .as_bytes()
                            .first()
                            .is_some_and(u8::is_ascii_lowercase) &&
                            segment.bytes().all(|byte| {
                                byte.is_ascii_lowercase() ||
                                    byte.is_ascii_digit() ||
                                    matches!(byte, b'-' | b'_')
                            })
                    }) &&
                    !entry.capability_version.is_empty() &&
                    entry.capability_version.len() <= 64 &&
                    entry.capability_version.bytes().all(|byte| {
                        byte.is_ascii_alphanumeric() ||
                            matches!(byte, b'.' | b'-' | b'+' | b'_')
                    }),
                "Invalid executable capability identity"
            );
            entry.capability_binding.validate()?;
            ensure!(
                catalog
                    .approvals
                    .entry(entry.capability_id)
                    .or_default()
                    .insert(entry.capability_version, entry.capability_binding)
                    .is_none(),
                "Repeated executable capability approval"
            );
        }
        Ok(catalog)
    }

    pub(crate) fn materialize(&self, definition: &mut Value) -> Result<()> {
        for step in definition
            .get_mut("pipeline")
            .and_then(Value::as_array_mut)
            .into_iter()
            .flatten()
        {
            if step.get("type").and_then(Value::as_str) != Some("algorithm") {
                continue;
            }
            if let Some(versions) = self.approved_versions(step) {
                let approved = approved_binding(step, versions)?;
                if let Some(expected) = step
                    .get("capability_binding")
                    .filter(|value| !value.is_null())
                {
                    compare_binding(expected, approved)?;
                }
                step.as_object_mut()
                    .context("Invalid algorithm step")?
                    .insert(
                        "capability_binding".to_owned(),
                        serde_json::to_value(approved)?,
                    );
            }
        }
        Ok(())
    }

    fn approved_versions(
        &self,
        step: &Value,
    ) -> Option<&BTreeMap<String, CapabilityBinding>> {
        self.approvals.get(step.get("capability_id")?.as_str()?)
    }

    pub(crate) fn validate(&self, definition: &Value) -> Result<()> {
        for source in definition
            .get("sources")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            ensure!(
                source.get("capability_binding").is_none_or(Value::is_null),
                "Executable capability bindings require algorithm steps"
            );
        }
        for step in definition
            .get("pipeline")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            let binding = step
                .get("capability_binding")
                .filter(|value| !value.is_null());
            if step.get("type").and_then(Value::as_str) != Some("algorithm") {
                ensure!(
                    binding.is_none(),
                    "Executable capability bindings require algorithm steps"
                );
                continue;
            }

            let versions = self.approved_versions(step);
            if versions.is_none() && binding.is_none() {
                continue;
            }
            let approved = approved_binding(
                step,
                versions.context("Executable capability is not approved")?,
            )?;
            compare_binding(
                binding
                    .context("Executable capability binding is required")?,
                approved,
            )?;
        }
        Ok(())
    }
}

fn approved_binding<'a>(
    step: &Value,
    versions: &'a BTreeMap<String, CapabilityBinding>,
) -> Result<&'a CapabilityBinding> {
    ensure!(
        step.get("model").is_none_or(Value::is_null) &&
            step.get("artifact_path").is_none_or(Value::is_null),
        "Executable capability cannot select a model or artifact path"
    );
    let version = step
        .get("capability_version")
        .and_then(Value::as_str)
        .context("Executable capability version is required")?;
    versions
        .get(version)
        .context("Executable capability version is not approved")
}

fn compare_binding(
    expected: &Value,
    approved: &CapabilityBinding,
) -> Result<()> {
    let candidate: CapabilityBinding =
        serde_json::from_value(expected.clone())
            .context("Invalid executable capability binding")?;
    ensure!(
        candidate == *approved,
        "Executable capability binding differs from the approved artifact or projection"
    );
    Ok(())
}
