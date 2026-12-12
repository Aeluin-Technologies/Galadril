//! Operator-approved executable releases and immutable source pins.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::domain::mcp_capability::McpToolBinding;
use crate::domain::resource_capability::{
    ResourceResolverBinding, ResourceResolverSelection,
};
use crate::domain::source_release::SourceRelease;

const MAX_CATALOG_BYTES: usize = 256 * 1024;
const MAX_CAPABILITIES: usize = 256;

/// Approved artifacts and result projections installed by the Registry host.
///
/// Tenant definitions can reference these bindings. Only deployment
/// configuration can populate this catalog.
#[derive(Default)]
pub struct ExecutableCapabilityCatalog {
    pub(crate) approvals: BTreeMap<String, BTreeMap<String, ApprovedRelease>>,
    pub(crate) legacy: BTreeMap<String, BTreeSet<Option<String>>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CatalogDocument {
    capabilities: Vec<Approval>,
    #[serde(default)]
    legacy_capabilities: Vec<LegacyApproval>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approval {
    capability_id: String,
    capability_version: String,
    capability_binding: Option<CapabilityBinding>,
    source_binding: Option<SourceRelease>,
    mcp_binding: Option<McpToolBinding>,
    resource_resolver_binding: Option<ResourceResolverBinding>,
}

pub(crate) type ReleaseDigest = [u8; 32];
pub(crate) type SourcePins = BTreeMap<String, ReleaseDigest>;

#[derive(Debug, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum ExecutableBinding {
    Algorithm(CapabilityBinding),
    Source(SourceRelease),
    McpTool(McpToolBinding),
    ResourceResolver(ResourceResolverBinding),
}

#[derive(Clone, Copy)]
pub(crate) enum ReleaseKind {
    Algorithm,
    Source,
    McpTool,
    ResourceResolver,
}

impl ExecutableBinding {
    pub(crate) fn kind(&self) -> ReleaseKind {
        match self {
            Self::Algorithm(_) => ReleaseKind::Algorithm,
            Self::Source(_) => ReleaseKind::Source,
            Self::McpTool(_) => ReleaseKind::McpTool,
            Self::ResourceResolver(_) => ReleaseKind::ResourceResolver,
        }
    }
}

pub(crate) struct ApprovedRelease {
    pub(crate) binding: ExecutableBinding,
    pub(crate) digest: ReleaseDigest,
}

impl ApprovedRelease {
    fn new(binding: ExecutableBinding) -> Result<Self> {
        let mut digest = Sha256::new();
        digest.update(b"galadril.executable.release.v1\0");
        digest.update(serde_json::to_vec(&binding)?);
        Ok(Self {
            binding,
            digest: digest.finalize().into(),
        })
    }

    fn algorithm(&self) -> Result<&CapabilityBinding> {
        match &self.binding {
            ExecutableBinding::Algorithm(binding) => Ok(binding),
            _ => anyhow::bail!("Capability release is not an algorithm step"),
        }
    }

    pub(crate) fn source(&self) -> Result<&SourceRelease> {
        match &self.binding {
            ExecutableBinding::Source(binding) => Ok(binding),
            _ => {
                anyhow::bail!("Capability release is not an ingestion source")
            },
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LegacyApproval {
    capability_id: String,
    capability_version: Option<String>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilityBinding {
    pub(crate) artifact_sha256: String,
    pub(crate) projection_version: u8,
    pub(crate) input_path: String,
    pub(crate) output_key: String,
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

pub(crate) fn valid_workload_alias(alias: &str) -> bool {
    alias.len() <= 64 &&
        alias.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        alias.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-'
        })
}

pub(crate) fn valid_capability_id(id: &str) -> bool {
    id.len() <= 128 &&
        id.split('.').count() >= 2 &&
        id.split('.').all(|segment| {
            segment
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_lowercase) &&
                segment.bytes().all(|byte| {
                    byte.is_ascii_lowercase() ||
                        byte.is_ascii_digit() ||
                        matches!(byte, b'-' | b'_')
                })
        })
}

pub(crate) fn valid_capability_version(version: &str) -> bool {
    !version.is_empty() &&
        version.len() <= 64 &&
        version.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() ||
                matches!(byte, b'.' | b'-' | b'+' | b'_')
        })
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
            document.capabilities.len() + document.legacy_capabilities.len() <=
                MAX_CAPABILITIES,
            "Executable capability catalog exceeds approval limit"
        );
        let mut catalog = Self::default();
        for entry in document.capabilities {
            ensure!(
                valid_capability_id(&entry.capability_id) &&
                    valid_capability_version(&entry.capability_version),
                "Invalid executable capability identity"
            );
            let binding = match (
                entry.capability_binding,
                entry.source_binding,
                entry.mcp_binding,
                entry.resource_resolver_binding,
            ) {
                (Some(algorithm), None, None, None) => {
                    algorithm.validate()?;
                    ExecutableBinding::Algorithm(algorithm)
                },
                (None, Some(source), None, None) => {
                    ExecutableBinding::Source(source)
                },
                (None, None, Some(mcp), None) => {
                    mcp.validate()?;
                    ExecutableBinding::McpTool(mcp)
                },
                (None, None, None, Some(resource)) => {
                    resource.validate()?;
                    ExecutableBinding::ResourceResolver(resource)
                },
                _ => anyhow::bail!(
                    "One approved capability binding is required"
                ),
            };
            let versions =
                catalog.approvals.entry(entry.capability_id).or_default();
            ensure!(
                versions.values().next().is_none_or(|entry| {
                    std::mem::discriminant(&entry.binding) ==
                        std::mem::discriminant(&binding)
                }),
                "An executable capability cannot change kinds"
            );
            ensure!(
                versions
                    .insert(
                        entry.capability_version,
                        ApprovedRelease::new(binding)?
                    )
                    .is_none(),
                "Repeated executable capability approval"
            );
        }
        for entry in document.legacy_capabilities {
            ensure!(
                valid_capability_id(&entry.capability_id) &&
                    entry
                        .capability_version
                        .as_deref()
                        .is_none_or(valid_capability_version) &&
                    !catalog.approvals.contains_key(&entry.capability_id),
                "Invalid or ambiguous legacy capability approval"
            );
            ensure!(
                catalog
                    .legacy
                    .entry(entry.capability_id)
                    .or_default()
                    .insert(entry.capability_version),
                "Repeated legacy capability approval"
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
    ) -> Option<&BTreeMap<String, ApprovedRelease>> {
        self.approvals.get(step.get("capability_id")?.as_str()?)
    }

    pub(crate) fn resource_resolver(
        &self,
        selection: &ResourceResolverSelection,
    ) -> Result<&ResourceResolverBinding> {
        let binding = self
            .approvals
            .get(&selection.capability_id)
            .and_then(|versions| versions.get(&selection.capability_version))
            .map(|release| &release.binding);
        match binding {
            Some(ExecutableBinding::ResourceResolver(resolver)) => {
                Ok(resolver)
            },
            _ => anyhow::bail!("Resource resolver release is not approved"),
        }
    }

    pub(crate) fn source_selection<'a>(
        &'a self,
        source: &Value,
    ) -> Result<Option<&'a ApprovedRelease>> {
        let Some(versions) = self.approved_versions(source) else {
            return Ok(None);
        };
        let approved = approved_release(source, versions)?;
        approved.source()?.validate_source(source)?;
        Ok(Some(approved))
    }

    pub(crate) fn source_pins(
        &self,
        definition: &Value,
    ) -> Result<SourcePins> {
        let mut pins = BTreeMap::new();
        for source in definition
            .get("sources")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            if let Some(approved) = self.source_selection(source)? {
                let id = source
                    .get("id")
                    .and_then(Value::as_str)
                    .context("Executable source block identity required")?;
                ensure!(
                    pins.insert(id.to_owned(), approved.digest).is_none(),
                    "Duplicate executable source block"
                );
            }
        }
        Ok(pins)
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
                    binding.is_none() &&
                        self.approved_versions(step).is_none(),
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
    versions: &'a BTreeMap<String, ApprovedRelease>,
) -> Result<&'a CapabilityBinding> {
    ensure!(
        step.get("model").is_none_or(Value::is_null) &&
            step.get("artifact_path").is_none_or(Value::is_null),
        "Executable capability cannot select a model or artifact path"
    );
    approved_release(step, versions)?.algorithm()
}

fn approved_release<'a>(
    step: &Value,
    versions: &'a BTreeMap<String, ApprovedRelease>,
) -> Result<&'a ApprovedRelease> {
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
