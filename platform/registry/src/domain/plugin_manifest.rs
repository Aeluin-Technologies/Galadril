//! Review-only projection of the SDK plugin manifest. Factory references are
//! inert.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use anyhow::{Context, Result, ensure};
use galadril_ontology::syntax::parse_source;
use serde::Deserialize;
use serde::de::{Error, MapAccess, SeqAccess, Visitor};
use serde_json::Value;

use crate::domain::capabilities::{
    valid_capability_id, valid_capability_version,
};
use crate::domain::frontend::FrontendDescriptor;
use crate::domain::gol::GolPackageOrigin;
use crate::domain::ontology_binding::OntologyBinding;
use crate::domain::source_plugin::SourceContribution;

mod science;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    #[serde(default = "manifest_v1")]
    schema_version: u8,
    id: String,
    version: String,
    #[serde(default)]
    requires: BTreeMap<String, String>,
    #[serde(default)]
    model_requirements: Vec<crate::domain::models::ModelRequirement>,
    #[serde(default)]
    ingestion_requirements: Vec<IngestionRequirement>,
    #[serde(default)]
    acquisition_sources: Vec<SourceContribution>,
    capabilities: Vec<Capability>,
    bindings: BTreeMap<String, Binding>,
    #[serde(default)]
    document_templates: Vec<String>,
    #[serde(default)]
    ontologies: Vec<Ontology>,
    #[serde(default)]
    ontology_dependencies: BTreeMap<String, OntologyDependency>,
    #[serde(default)]
    services: BTreeMap<String, String>,
    #[serde(default)]
    frontend: BTreeMap<String, FrontendDescriptor>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct IngestionRequirement {
    slot: String,
    pipeline_id: String,
    source_id: String,
}

const fn manifest_v1() -> u8 {
    1
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Capability {
    id: String,
    #[serde(rename = "origin")]
    _origin: Option<CapabilityOrigin>,
    plugin_id: Option<String>,
    plugin_version: Option<String>,
    execution: Option<Execution>,
    compatibility: Option<Value>,
    execution_profile: Option<Value>,
    kind: CapabilityKind,
    targets: Vec<Target>,
    name: String,
    description: String,
    parameters_schema: Value,
    step_type: Option<StepKind>,
    model_class: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum CapabilityOrigin {
    Plugin,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Execution {
    Registered,
    Declared,
}

#[derive(Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
enum CapabilityKind {
    Input,
    Output,
    Algorithm,
    Model,
    Skill,
    Mcp,
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Target {
    Pipeline,
    Scribe,
}

#[derive(Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
enum StepKind {
    Source,
    Sink,
    Inference,
    Resolve,
    Causal,
    Dbt,
    Algorithm,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding {
    pipeline: Option<String>,
    proposal: Option<String>,
    proposal_schema: Option<Value>,
    scribe: Option<String>,
    mcp_provider: Option<String>,
    mcp: Option<McpKind>,
    model: Option<String>,
    skill: Option<String>,
    #[serde(default)]
    skill_references: Vec<String>,
    service: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum McpKind {
    Registry,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OntologyDependency {
    plugin_id: String,
    version: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ontology {
    id: String,
    version: String,
    name: String,
    files: Vec<String>,
    #[serde(default)]
    requires_plugins: BTreeMap<String, String>,
    #[serde(default)]
    contracts: BTreeMap<String, OntologyContract>,
    #[serde(default)]
    bindings: BTreeMap<String, Value>,
    #[serde(default)]
    imports: Vec<OntologyImport>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OntologyContract {
    mode: Option<ContractMode>,
    #[serde(default)]
    targets: Vec<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum ContractMode {
    Optional,
    Required,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OntologyImport {
    id: String,
    version: String,
}

pub(super) struct ManifestInventory {
    pub(super) plugin_id: String,
    pub(super) version: String,
    pub(super) capabilities: BTreeSet<String>,
    pub(super) scientific_anchors: BTreeMap<String, String>,
    pub(super) external_contexts: BTreeMap<String, OntologyBinding>,
}

pub(super) fn validate_manifest(
    manifest_text: &str,
    files: &BTreeMap<String, String>,
) -> Result<ManifestInventory> {
    let manifest = Manifest::parse(manifest_text.as_bytes())?;
    let mut scientific_anchors = BTreeMap::new();
    let external_contexts =
        manifest.validate(files, &mut scientific_anchors)?;
    Ok(ManifestInventory {
        plugin_id: manifest.id,
        version: manifest.version,
        external_contexts,
        scientific_anchors,
        capabilities: manifest
            .capabilities
            .into_iter()
            .map(|item| item.id)
            .collect(),
    })
}

pub(super) fn reviewed_sources(
    bytes: &[u8],
) -> Result<Vec<SourceContribution>> {
    Ok(Manifest::parse(bytes)?.acquisition_sources)
}

impl Manifest {
    fn parse(bytes: &[u8]) -> Result<Self> {
        ensure!(bytes.len() <= 2 * 1024 * 1024, "Oversized plugin manifest");
        let _: UniqueJson = serde_json::from_slice(bytes)?;
        let manifest: Self = serde_json::from_slice(bytes)?;
        manifest.validate_inventory()?;
        Ok(manifest)
    }

    fn validate_inventory(&self) -> Result<()> {
        ensure!(
            self.schema_version == 1 &&
                valid_plugin(&self.id) &&
                valid_capability_version(&self.version) &&
                self.requires.len() <= 32 &&
                !self.requires.contains_key(&self.id) &&
                valid_dependencies(&self.requires) &&
                self.capabilities.len() <= 128 &&
                self.bindings.len() <= 128 &&
                self.frontend.len() <= 32 &&
                self.services.len() <= 16 &&
                self.acquisition_sources.len() <= 32 &&
                self.ontologies.len() <= 32 &&
                self.document_templates.len() <= 32,
            "Invalid plugin manifest identity or inventory"
        );
        let mut sources = BTreeSet::new();
        for source in &self.acquisition_sources {
            source.validate()?;
            ensure!(sources.insert(&source.id), "Repeated acquisition source");
        }
        Ok(())
    }

    fn validate(
        &self,
        files: &BTreeMap<String, String>,
        scientific_anchors: &mut BTreeMap<String, String>,
    ) -> Result<BTreeMap<String, OntologyBinding>> {
        let mut slots = BTreeSet::new();
        ensure!(
            self.model_requirements.len() <= 32 &&
                self.model_requirements
                    .iter()
                    .all(|item| slots.insert(item.slot.as_str())),
            "Invalid model requirement"
        );
        let mut routes = BTreeSet::new();
        ensure!(
            self.ingestion_requirements.len() <= 32 &&
                self.ingestion_requirements.iter().all(|route| {
                    [&route.slot, &route.pipeline_id, &route.source_id]
                        .into_iter()
                        .all(|field| crate::domain::models::name(field)) &&
                        routes.insert(&route.slot)
                }),
            "Invalid ingestion requirement"
        );
        let prefix = format!("{}.", self.id);
        let mut capabilities = BTreeSet::new();
        for item in &self.capabilities {
            item.validate(self, &prefix)?;
            if let Some(key) = science::validate(item, self)? {
                scientific_anchors.insert(item.id.clone(), key);
            }
            ensure!(
                capabilities.insert(item.id.as_str()),
                "Repeated plugin capability"
            );
        }
        ensure!(
            (self.bindings.is_empty() ||
                self.bindings.len() == capabilities.len()) &&
                self.bindings
                    .keys()
                    .chain(self.frontend.keys())
                    .all(|id| capabilities.contains(id.as_str())),
            "Unknown plugin capability binding"
        );
        let external = self.external_contexts()?;
        let factory_prefix = format!("galadril_plugins.{}.", self.id);
        for (alias, factory) in &self.services {
            ensure!(
                valid_segment(alias) &&
                    valid_factory(factory, &factory_prefix),
                "Invalid inert service reference"
            );
        }
        for binding in self.bindings.values() {
            binding.validate(files, &self.services, &factory_prefix)?;
        }
        ensure!(
            self.document_templates
                .iter()
                .all(|path| reference_exists(files, path, ".json")),
            "Invalid document template reference"
        );
        let ontologies =
            validate_ontologies(&self.ontologies, files, &capabilities)?;
        validate_resources(files, &ontologies)?;
        Ok(external)
    }

    fn external_contexts(&self) -> Result<BTreeMap<String, OntologyBinding>> {
        let mut external = BTreeMap::new();
        let mut used = BTreeSet::new();
        for (id, frontend) in &self.frontend {
            FrontendDescriptor::parse(&serde_json::to_string(frontend)?)?;
            let Some(context) = frontend.business_context() else {
                continue;
            };
            if let Some(package) =
                self.ontologies.iter().find(|p| p.id == context.ontology_id)
            {
                ensure!(
                    package
                        .requires_plugins
                        .iter()
                        .all(|(plugin, version)| self.requires.get(plugin) ==
                            Some(version)),
                    "Unpinned package requirement"
                );
                continue;
            }
            let pin = self
                .ontology_dependencies
                .get(&context.ontology_id)
                .context("Missing ontology dependency")?;
            let version = self
                .requires
                .get(&pin.plugin_id)
                .context("Missing package owner requirement")?;
            let origin = GolPackageOrigin {
                plugin_id: pin.plugin_id.clone(),
                plugin_version: version.clone(),
                package_version: pin.version.clone(),
            };
            origin.validate()?;
            external.insert(
                id.clone(),
                OntologyBinding::external(context.ontology_id.clone(), origin),
            );
            used.insert(&context.ontology_id);
        }
        ensure!(
            used.len() == self.ontology_dependencies.len(),
            "Unused or shadowed package requirement"
        );
        Ok(external)
    }
}

impl Capability {
    fn validate(&self, manifest: &Manifest, prefix: &str) -> Result<()> {
        ensure!(
            valid_capability_id(&self.id) &&
                self.id.starts_with(prefix) &&
                self.plugin_id
                    .as_deref()
                    .is_none_or(|id| id == manifest.id) &&
                self.plugin_version
                    .as_deref()
                    .is_none_or(|version| version == manifest.version) &&
                (1..=2).contains(&self.targets.len()) &&
                self.targets.iter().collect::<BTreeSet<_>>().len() ==
                    self.targets.len() &&
                label(&self.name, 128) &&
                label(&self.description, 4096) &&
                self.parameters_schema.is_object() &&
                self.model_class
                    .as_deref()
                    .is_none_or(|value| label(value, 256)),
            "Invalid plugin capability metadata"
        );
        ensure!(
            self.kind != CapabilityKind::Input ||
                self.step_type == Some(StepKind::Source),
            "Invalid input capability"
        );
        if let Some(value) = &self.compatibility {
            ensure!(value.is_object(), "Invalid compatibility metadata");
            validate_data(value, 0)?;
        }
        if let Some(value) = &self.execution_profile {
            ensure!(value.is_object(), "Invalid execution profile metadata");
            validate_data(value, 0)?;
        }
        validate_data(&self.parameters_schema, 0)
    }
}

impl Binding {
    fn validate(
        &self,
        files: &BTreeMap<String, String>,
        services: &BTreeMap<String, String>,
        prefix: &str,
    ) -> Result<()> {
        let factories = [
            &self.pipeline,
            &self.proposal,
            &self.scribe,
            &self.mcp_provider,
            &self.model,
        ];
        ensure!(
            factories
                .into_iter()
                .flatten()
                .all(|path| valid_factory(path, prefix)) &&
                self.service
                    .as_deref()
                    .is_none_or(|alias| services.contains_key(alias)) &&
                self.skill.as_deref().is_none_or(|path| reference_exists(
                    files, path, ".md"
                )) &&
                self.skill_references.len() <= 8 &&
                (self.skill.is_some() || self.skill_references.is_empty()) &&
                self.skill_references
                    .iter()
                    .all(|path| reference_exists(files, path, ".md")) &&
                self.proposal.is_some() == self.proposal_schema.is_some(),
            "Invalid inert binding reference"
        );
        if let Some(schema) = &self.proposal_schema {
            ensure!(schema.is_object(), "Invalid inert proposal schema");
            validate_data(schema, 0)?;
        }
        ensure!(
            self.mcp.is_none() ||
                (factories.into_iter().all(Option::is_none) &&
                    self.skill.is_none() &&
                    self.service.is_none()),
            "Incompatible inert MCP binding"
        );
        Ok(())
    }
}

fn validate_ontologies<'a>(
    ontologies: &'a [Ontology],
    files: &BTreeMap<String, String>,
    capabilities: &BTreeSet<&str>,
) -> Result<BTreeSet<&'a str>> {
    let mut ids = BTreeMap::new();
    let mut paths = BTreeSet::new();
    for ontology in ontologies {
        ensure!(
            valid_capability_id(&ontology.id) &&
                valid_capability_version(&ontology.version) &&
                ids.insert(ontology.id.as_str(), ontology.version.as_str())
                    .is_none() &&
                label(&ontology.name, 256) &&
                (1..=32).contains(&ontology.files.len()) &&
                ontology.requires_plugins.len() <= 32 &&
                valid_dependencies(&ontology.requires_plugins) &&
                ontology.imports.len() <= 32 &&
                ontology.contracts.len() <= 128 &&
                ontology.bindings.len() <= 128,
            "Invalid ontology inventory"
        );
        for path in &ontology.files {
            ensure!(
                reference_exists(files, path, ".gol") &&
                    paths.insert(path.as_str()),
                "Invalid or repeated ontology path"
            );
        }
        for (id, contract) in &ontology.contracts {
            ensure!(
                capabilities.contains(id.as_str()) &&
                    contract.targets.len() <= 256 &&
                    contract
                        .targets
                        .iter()
                        .all(|target| label(target, 256)),
                "Invalid ontology contract"
            );
        }
        for (id, binding) in &ontology.bindings {
            ensure!(
                capabilities.contains(id.as_str()) && binding.is_object(),
                "Invalid ontology binding"
            );
            validate_data(binding, 0)?;
        }
    }
    for ontology in ontologies {
        for imported in &ontology.imports {
            ensure!(
                imported.id != ontology.id &&
                    ids.get(imported.id.as_str()) ==
                        Some(&imported.version.as_str()),
                "Ontology import does not identify a packaged release"
            );
        }
    }
    Ok(paths)
}

fn validate_resources(
    files: &BTreeMap<String, String>,
    ontologies: &BTreeSet<&str>,
) -> Result<()> {
    for (path, text) in files {
        if path == "plugin.json" {
            continue;
        }
        // Match the ZIP allowlist exactly so each resource reaches its
        // intended validator.
        match path.rsplit_once('.') {
            Some((_, "gol")) => {
                ensure!(
                    ontologies.contains(path.as_str()),
                    "Undeclared ontology source"
                );
                parse_source(path, text)
                    .map_err(|_| anyhow::anyhow!("Invalid ontology syntax"))?;
            },
            Some((_, "md")) => {
                ensure!(
                    inert_text(text),
                    "Active content in plugin documentation"
                );
            },
            _ => {
                let _: UniqueJson = serde_json::from_str(text)
                    .context("Invalid plugin JSON resource")?;
                let data: Value = serde_json::from_str(text)
                    .context("Invalid plugin JSON resource")?;
                ensure!(
                    data.is_object() || data.is_array(),
                    "Invalid plugin data object"
                );
                validate_data(&data, 0)?;
            },
        }
    }
    Ok(())
}

fn validate_data(value: &Value, depth: usize) -> Result<()> {
    ensure!(depth <= 32, "Plugin data exceeds structure limit");
    match value {
        Value::Object(object) => {
            for (key, value) in object {
                ensure!(
                    !matches!(
                        key.as_str(),
                        "__proto__" |
                            "constructor" |
                            "prototype" |
                            "script" |
                            "javascript" |
                            "wasm" |
                            "html" |
                            "renderer" |
                            "artifact_url"
                    ),
                    "Active content in plugin data"
                );
                validate_data(value, depth + 1)?;
            }
        },
        Value::Array(values) => {
            for value in values {
                validate_data(value, depth + 1)?;
            }
        },
        Value::String(text) => {
            ensure!(inert_text(text), "Active content in plugin data")
        },
        _ => {},
    }
    Ok(())
}

fn inert_text(text: &str) -> bool {
    let lowercase = text.to_ascii_lowercase();
    ![
        "<script",
        "<iframe",
        "<object",
        "<embed",
        "<svg",
        "<style",
        "<link",
        "<meta",
        "<form",
        "javascript:",
        "data:text/html",
        "<!doctype html",
    ]
    .iter()
    .any(|marker| lowercase.contains(marker))
}

fn label(text: &str, limit: usize) -> bool {
    !text.trim().is_empty() && text.len() <= limit && inert_text(text)
}

fn valid_dependencies(dependencies: &BTreeMap<String, String>) -> bool {
    dependencies.iter().all(|(id, version)| {
        valid_plugin(id) && valid_capability_version(version)
    })
}

fn valid_plugin(id: &str) -> bool {
    valid_segment(id) && !matches!(id, "core" | "user")
}

fn valid_segment(id: &str) -> bool {
    id.len() <= 64 &&
        id.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        id.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() && !byte.is_ascii_uppercase() ||
                matches!(byte, b'-' | b'_')
        })
}

fn valid_factory(reference: &str, prefix: &str) -> bool {
    reference.len() <= 192 &&
        reference.starts_with(prefix) &&
        reference.split('.').all(|segment| {
            segment.as_bytes().first().is_some_and(|byte| {
                byte.is_ascii_alphabetic() || *byte == b'_'
            }) && segment
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
        })
}

fn reference_exists(
    files: &BTreeMap<String, String>,
    path: &str,
    suffix: &str,
) -> bool {
    path.ends_with(suffix) && valid_path(path) && files.contains_key(path)
}

// Decode before typed projection so a repeated member cannot acquire a
// different meaning in a reviewer or a later consumer of the same archive.
struct UniqueJson;

impl<'de> Deserialize<'de> for UniqueJson {
    fn deserialize<D: serde::Deserializer<'de>>(
        deserializer: D,
    ) -> Result<Self, D::Error> {
        deserializer.deserialize_any(UniqueJsonVisitor)
    }
}

struct UniqueJsonVisitor;

impl<'de> Visitor<'de> for UniqueJsonVisitor {
    type Value = UniqueJson;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("JSON with unique object keys")
    }

    fn visit_map<A: MapAccess<'de>>(
        self,
        mut entries: A,
    ) -> Result<Self::Value, A::Error> {
        let mut keys = BTreeSet::new();
        while let Some(key) = entries.next_key::<String>()? {
            if !keys.insert(key) {
                return Err(A::Error::custom("Repeated plugin JSON key"));
            }
            let _: UniqueJson = entries.next_value()?;
        }
        Ok(UniqueJson)
    }

    fn visit_seq<A: SeqAccess<'de>>(
        self,
        mut entries: A,
    ) -> Result<Self::Value, A::Error> {
        while entries.next_element::<UniqueJson>()?.is_some() {}
        Ok(UniqueJson)
    }

    fn visit_str<E: Error>(self, _value: &str) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }

    fn visit_unit<E: Error>(self) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }

    fn visit_bool<E: Error>(self, _value: bool) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }

    fn visit_i64<E: Error>(self, _value: i64) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }

    fn visit_u64<E: Error>(self, _value: u64) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }

    fn visit_f64<E: Error>(self, _value: f64) -> Result<Self::Value, E> {
        Ok(UniqueJson)
    }
}

pub(super) fn valid_path(path: &str) -> bool {
    !path.is_empty() &&
        path.len() <= 192 &&
        path.split('/').count() <= 8 &&
        path.split('/').all(|segment| {
            segment
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_alphanumeric) &&
                !segment.ends_with('.') &&
                !windows_device(segment) &&
                segment.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() ||
                        matches!(byte, b'-' | b'_' | b'.')
                })
        })
}

fn windows_device(segment: &str) -> bool {
    let stem = segment.split_once('.').map_or(segment, |(stem, _)| stem);
    let name = stem.to_ascii_uppercase();
    matches!(name.as_str(), "CON" | "NUL" | "AUX" | "PRN") ||
        matches!(
            name.as_bytes(),
            [b'C', b'O', b'M', b'0'..=b'9'] | [b'L', b'P', b'T', b'0'..=b'9']
        )
}

#[cfg(test)]
mod acquisition_tests {
    use super::*;

    #[test]
    fn reviews_inert_acquisition_sources() -> Result<()> {
        let manifest = serde_json::json!({
            "schema_version": 1, "id": "sample", "version": "1.0.0",
            "capabilities": [], "bindings": {},
            "acquisition_sources": [{
                "id": "sample_feed", "title": "Sample feed", "component": "kafka",
                "adapter": "sample_reader", "digest": "a".repeat(64)
            }]
        });
        validate_manifest(&manifest.to_string(), &BTreeMap::new())?;
        Ok(())
    }
}
