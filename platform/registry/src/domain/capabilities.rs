//! Operator-approved executable releases and immutable source pins.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::domain::frontend::FrontendDescriptor;
use crate::domain::gol::linkage::CompositionBinding;
use crate::domain::gol::scientific::{ScientificApproval, ScientificBinding};
use crate::domain::marketplace::{InstallationSchema, MarketplaceDescriptor};
use crate::domain::mcp_capability::McpToolBinding;
use crate::domain::ontology_binding::OntologyBinding;
use crate::domain::plugin_archive::PluginArchiveReceipt;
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
    global: ReleaseSet,
    tenants: BTreeMap<String, ReleaseSet>,
}

type Versions = BTreeMap<String, Arc<ApprovedRelease>>;

/// One tenant's approved releases. Immutable global artifacts are shared,
/// while the tenant indexes and activation state remain separate.
#[derive(Clone, Default)]
pub(crate) struct ReleaseSet {
    pub(crate) approvals: BTreeMap<String, Versions>,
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
    tenant_archive: Option<TenantArchive>,
    capability_id: String,
    capability_version: String,
    capability_binding: Option<CapabilityBinding>,
    source_binding: Option<SourceRelease>,
    mcp_binding: Option<McpToolBinding>,
    resource_resolver_binding: Option<ResourceResolverBinding>,
    frontend: Option<FrontendDescriptor>,
    marketplace: Option<MarketplaceDescriptor>,
    ontology_binding: Option<OntologyBinding>,
    #[serde(default, deserialize_with = "composition_pin")]
    composition_binding: Option<CompositionBinding>,
    #[serde(default, deserialize_with = "scientific_pin")]
    scientific_binding: Option<ScientificApproval>,
}

fn scientific_pin<'de, D: serde::Deserializer<'de>>(
    value: D,
) -> Result<Option<ScientificApproval>, D::Error> {
    ScientificApproval::deserialize(value).map(Some)
}

fn composition_pin<'de, D: serde::Deserializer<'de>>(
    value: D,
) -> Result<Option<CompositionBinding>, D::Error> {
    CompositionBinding::deserialize(value).map(Some)
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct TenantArchive {
    tenant_id: String,
    sha256: String,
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
    archive_sha256: Option<String>,
    pub(crate) binding: ExecutableBinding,
    pub(crate) digest: ReleaseDigest,
    pub(crate) digest_hex: String,
    pub(crate) frontend_json: Option<String>,
    pub(crate) marketplace_json: Option<String>,
    pub(crate) installation: Option<InstallationSchema>,
    pub(crate) ontology_binding: Option<OntologyBinding>,
    pub(crate) context_ontology: Option<String>,
    pub(crate) composition_binding: Option<CompositionBinding>,
    pub(crate) scientific_binding: Option<ScientificBinding>,
}

impl ApprovedRelease {
    fn matches_scientific_archive(
        &self,
        id: &str,
        receipt: &PluginArchiveReceipt,
    ) -> bool {
        self.scientific_binding.as_ref().is_none_or(|pin| {
            receipt.scientific_anchors.get(id).map(String::as_str) ==
                Some(pin.anchor())
        })
    }

    pub(crate) fn submitted(
        &self,
        id: &str,
        version: &str,
        state: &crate::domain::state::TenantState,
    ) -> bool {
        self.archive_sha256.as_ref().is_none_or(|digest| {
            let namespace = capability_namespace(id);
            state.plugin_archives.get(digest).is_some_and(|record| {
                record.receipt.sha256 == *digest &&
                    record.receipt.plugin_id == namespace &&
                    record.receipt.version == version &&
                    record.receipt.capabilities.contains(id) &&
                    self.matches_scientific_archive(id, &record.receipt) &&
                    record.receipt.external_contexts.get(id) ==
                        self.ontology_binding
                            .as_ref()
                            .filter(|pin| !pin.owns(id))
            }) && state.plugin_archives.values().all(|record| {
                record.receipt.plugin_id != namespace ||
                    record.receipt.version != version ||
                    record.receipt.sha256 == *digest
            })
        })
    }

    fn new(
        (id, version): (&str, &str),
        binding: ExecutableBinding,
        (composition_binding, science): (
            Option<CompositionBinding>,
            Option<ScientificApproval>,
        ),
        archive: Option<&TenantArchive>,
        frontend: Option<FrontendDescriptor>,
        marketplace: Option<MarketplaceDescriptor>,
        ontology_binding: Option<OntologyBinding>,
    ) -> Result<Self> {
        let mut digest = Sha256::new();
        digest.update(b"galadril.executable.release.v1\0");
        digest.update(serde_json::to_vec(&binding)?);
        if let Some(source) = archive {
            ensure!(
                crate::domain::identity::valid_tenant(&source.tenant_id) &&
                    crate::domain::source_schema::valid_sha256(
                        &source.sha256
                    ) &&
                    marketplace
                        .as_ref()
                        .is_some_and(|card| !card.official()),
                "Invalid private plugin approval"
            );
            digest.update(b"\0galadril.tenant_archive.v1\0");
            digest.update(serde_json::to_vec(source)?);
        } else {
            ensure!(
                marketplace
                    .as_ref()
                    .is_none_or(MarketplaceDescriptor::official),
                "A non-official listing requires a tenant archive"
            );
        }
        if let Some(pin) = &composition_binding {
            pin.validate(id, version, &binding)?;
            digest.update(b"\0galadril.composition.binding.v1\0");
            digest.update(serde_json::to_vec(&(id, version, pin))?);
        }
        let scientific_binding = science
            .map(|approval| {
                approval.approve(
                    id,
                    version,
                    &binding,
                    composition_binding.as_ref(),
                )
            })
            .transpose()?;
        if let Some(pin) = &scientific_binding {
            digest.update(b"\0galadril.scientific.binding.v1\0");
            digest.update(pin.commitment()?);
        }
        if let Some(pin) = &ontology_binding {
            pin.validate(id, version, frontend.as_ref())?;
            digest.update(b"\0galadril.ontology.binding.v1\0");
            digest.update(serde_json::to_vec(pin)?);
        }
        let context_ontology = frontend
            .as_ref()
            .and_then(FrontendDescriptor::business_context)
            .map(|context| context.ontology_id.clone());
        let frontend_json =
            frontend.map(FrontendDescriptor::into_json).transpose()?;
        if let Some(frontend) = &frontend_json {
            // Releases without a descriptor keep their historical fingerprint.
            digest.update(b"\0galadril.frontend.v1\0");
            digest.update(frontend.as_bytes());
        }
        let installation = marketplace
            .as_ref()
            .and_then(MarketplaceDescriptor::installation)
            .cloned();
        let marketplace_json = marketplace
            .map(MarketplaceDescriptor::into_json)
            .transpose()?;
        if let Some(marketplace) = &marketplace_json {
            digest.update(b"\0galadril.marketplace.v1\0");
            digest.update(marketplace.as_bytes());
        }
        if installation.is_some() || archive.is_some() {
            digest.update(b"\0galadril.installation.release.v1\0");
            digest.update(id.as_bytes());
            digest.update(b"\0");
            digest.update(version.as_bytes());
        }
        let digest = digest.finalize();
        let digest_hex = format!("{digest:x}");
        Ok(Self {
            archive_sha256: archive.map(|source| source.sha256.clone()),
            binding,
            digest: digest.into(),
            digest_hex,
            frontend_json,
            marketplace_json,
            ontology_binding,
            context_ontology,
            composition_binding,
            scientific_binding,
            installation,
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

impl CapabilityBinding {
    fn validate(&self, composed: bool) -> Result<()> {
        ensure!(
            self.artifact_sha256.len() == 64 &&
                self.artifact_sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() ||
                        (b'a'..=b'f').contains(&byte)),
            "Invalid executable artifact digest"
        );
        ensure!(
            (self.projection_version == 1 || composed) &&
                crate::domain::gol::projection::valid_algorithm_projection(
                    u32::from(self.projection_version),
                    &self.input_path,
                    &self.output_key,
                ),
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

pub(crate) fn capability_namespace(id: &str) -> &str {
    id.split_once('.').map_or(id, |(namespace, _)| namespace)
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
            ensure!(
                entry
                    .marketplace
                    .as_ref()
                    .and_then(MarketplaceDescriptor::installation)
                    .is_none_or(|schema| schema
                        .dependencies()
                        .all(|(id, _)| id != entry.capability_id)),
                "A release cannot require another version of its own capability"
            );
            let binding = match (
                entry.capability_binding,
                entry.source_binding,
                entry.mcp_binding,
                entry.resource_resolver_binding,
            ) {
                (Some(algorithm), None, None, None) => {
                    algorithm.validate(entry.composition_binding.is_some())?;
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
            let approved = ApprovedRelease::new(
                (&entry.capability_id, &entry.capability_version),
                binding,
                (entry.composition_binding, entry.scientific_binding),
                entry.tenant_archive.as_ref(),
                entry.frontend,
                entry.marketplace,
                entry.ontology_binding,
            )?;
            let scope = match entry.tenant_archive {
                Some(archive) => {
                    catalog.tenants.entry(archive.tenant_id).or_default()
                },
                None => &mut catalog.global,
            };
            let versions =
                scope.approvals.entry(entry.capability_id).or_default();
            ensure!(
                versions.values().next().is_none_or(|entry| {
                    std::mem::discriminant(&entry.binding) ==
                        std::mem::discriminant(&approved.binding)
                }),
                "An executable capability cannot change kinds"
            );
            ensure!(
                versions
                    .insert(entry.capability_version, Arc::new(approved))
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
                    !catalog
                        .global
                        .approvals
                        .contains_key(&entry.capability_id),
                "Invalid or ambiguous legacy capability approval"
            );
            ensure!(
                catalog
                    .global
                    .legacy
                    .entry(entry.capability_id)
                    .or_default()
                    .insert(entry.capability_version),
                "Repeated legacy capability approval"
            );
        }
        catalog.global.validate_ontology_bindings()?;
        for local in catalog.tenants.values_mut() {
            let mut archive_pins = BTreeMap::new();
            for (id, versions) in &local.approvals {
                let namespace = capability_namespace(id);
                ensure!(
                    !catalog.global.reserves_namespace(namespace),
                    "A tenant approval cannot claim a global plugin namespace"
                );
                for (version, approval) in versions {
                    let digest = approval.archive_sha256.as_deref().context(
                        "Tenant plugin approval lacks an archive pin",
                    )?;
                    ensure!(
                        archive_pins
                            .insert((namespace, version.as_str()), digest)
                            .is_none_or(|previous| previous == digest),
                        "A tenant plugin release cannot bind different archives"
                    );
                }
            }
            local.approvals.extend(catalog.global.approvals.clone());
            local.legacy.clone_from(&catalog.global.legacy);
            local.validate_ontology_bindings()?;
        }
        Ok(catalog)
    }

    pub(crate) fn for_tenant(&self, tenant: &str) -> &ReleaseSet {
        self.tenants.get(tenant).unwrap_or(&self.global)
    }

    /// Validate a submission against operator reservations and tenant-local
    /// archive pins before any quarantined state can be written.
    pub(crate) fn permits_archive(
        &self,
        tenant: &str,
        receipt: &PluginArchiveReceipt,
    ) -> bool {
        !self.global.reserves_namespace(&receipt.plugin_id) &&
            self.tenants.get(tenant).is_none_or(|local| {
                local
                    .approvals
                    .iter()
                    .filter(|(id, _)| {
                        capability_namespace(id) == receipt.plugin_id
                    })
                    .all(|(id, versions)| {
                        versions.get(&receipt.version).is_none_or(|approval| {
                            approval.archive_sha256.as_deref() ==
                                Some(receipt.sha256.as_str()) &&
                                approval
                                    .matches_scientific_archive(id, receipt)
                        })
                    })
            })
    }
}

impl ReleaseSet {
    fn reserves_namespace(&self, namespace: &str) -> bool {
        self.approvals
            .keys()
            .chain(self.legacy.keys())
            .any(|id| capability_namespace(id) == namespace)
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

    fn approved_versions(&self, step: &Value) -> Option<&Versions> {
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
    versions: &'a Versions,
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
    versions: &'a Versions,
) -> Result<&'a ApprovedRelease> {
    let version = step
        .get("capability_version")
        .and_then(Value::as_str)
        .context("Executable capability version is required")?;
    versions
        .get(version)
        .map(Arc::as_ref)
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
