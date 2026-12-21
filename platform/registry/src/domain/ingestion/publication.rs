//! Project logical destinations from deployed roots without interpreting
//! plugin code.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use regex::{Regex, RegexBuilder};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::{IngestionContract, IngestionFormat};
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::models::{ModelRequirement, name};

/// One candidate destination. The caller must independently verify the
/// deployed block, active GOL generation and principal's current permissions.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PublishedIngestion {
    /// Logical media and processing constraints.
    pub contract: IngestionContract,
    /// Empty only when the legacy source had no explicit group predicate.
    pub group_id: String,
    /// Root publication identifier.
    pub pipeline_id: String,
    /// Immutable deployed root revision.
    pub revision_id: String,
    /// Producer identity in that root.
    pub source_id: String,
    /// Direct consuming block whose GOL binding must be checked.
    pub block_id: String,
    /// Producer capability selected on the source itself.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_capability_id: Option<String>,
    /// Immutable release of the source producer.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_capability_version: Option<String>,
    /// Capability of the direct recipient, derived only from the published
    /// block.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub capability_id: Option<String>,
    /// Capability release selected by the same published block.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub capability_version: Option<String>,
    /// Published key filter, never supplied by an uploader.
    pub match_pattern: String,
}

// Vision accepts at most one MiB per framed record. Keep room for the
// authenticated observation, lineage and Avro envelope around inline text.
const INLINE_TEXT_BYTES: u64 = 768 * 1024;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Secondary {
    match_pattern: String,
    contract: IngestionContract,
}

fn matcher(pattern: &str) -> Result<Regex> {
    ensure!(
        (1..=4096).contains(&pattern.len()),
        "Invalid ingestion pattern"
    );
    Ok(RegexBuilder::new(pattern)
        .size_limit(1024 * 1024)
        .dfa_size_limit(1024 * 1024)
        .build()?)
}

fn text<'a>(item: &'a Value, key: &str) -> Option<&'a str> {
    item.get(key).and_then(Value::as_str)
}

fn declared(source: &Value) -> bool {
    ["ingestion", "ingestion_block", "secondary_ingestion"]
        .iter()
        .any(|key| source.get(key).is_some_and(|v| !v.is_null()))
}

fn media(source: &Value) -> Result<Vec<String>> {
    match source.get("content_types") {
        Some(value) => Ok(serde_json::from_value(value.clone())?),
        None => Ok(Vec::new()),
    }
}

fn derived_formats(source: &Value) -> Result<Vec<IngestionFormat>> {
    let parser = text(source, "parser").unwrap_or("metadata");
    let filter = media(source)?;
    let mapping = [
        ("text", "text/plain", "txt"),
        ("csv", "text/csv", "csv"),
        ("tsv", "text/tab-separated-values", "tsv"),
        ("json", "application/json", "json"),
        ("jsonl", "application/x-ndjson", "jsonl ndjson"),
        ("document", "application/pdf", "pdf"),
        ("document", "application/zip", "zip"),
        ("image", "image/png", "png"),
        ("image", "image/jpeg", "jpg jpeg"),
        ("image", "image/webp", "webp"),
        ("audio", "audio/wav", "wav"),
        ("audio", "audio/mpeg", "mp3"),
        ("video", "video/mp4", "mp4"),
    ];
    Ok(mapping
        .into_iter()
        .filter(|(kind, mime, _)| {
            let eligible = parser == *kind ||
                matches!(
                    (parser, *kind),
                    ("sensor_json", "json") | ("ndjson", "jsonl")
                ) ||
                (matches!(parser, "binary" | "passthrough" | "metadata") &&
                    !filter.is_empty());
            eligible &&
                (filter.is_empty() ||
                    filter.iter().any(|item| item.as_str() == *mime))
        })
        .map(|(_, mime, extensions)| IngestionFormat {
            media_type: mime.into(),
            extensions: extensions
                .split_whitespace()
                .map(str::to_owned)
                .collect(),
        })
        .collect())
}

fn selected_step<'a>(source: &Value, steps: &'a [Value]) -> Option<&'a Value> {
    let id = text(source, "id")?;
    let block = text(source, "ingestion_block");
    let mut consumers = steps.iter().filter(|step| {
        // Only manual steps subscribe to upstream events in Vision.
        step.pointer("/params/trigger")
            .is_none_or(|trigger| trigger == "manual") &&
            block.is_none_or(|target| text(step, "step") == Some(target)) &&
            step.get("input_from")
                .and_then(Value::as_array)
                .is_some_and(|inputs| inputs.iter().any(|v| v == id))
    });
    // Ordering cannot choose a destination. A legacy fan-out can still
    // run, but requires an explicit selector to accept new uploads.
    let selected = consumers.next()?;
    consumers.next().is_none().then_some(selected)
}

fn accepts_parser(parser: &str, media: &str) -> bool {
    match parser {
        "csv" => media == "text/csv",
        "tsv" => media == "text/tab-separated-values",
        "json" | "sensor_json" => media == "application/json",
        "ndjson" | "jsonl" => media == "application/x-ndjson",
        "text" => matches!(media, "text/plain" | "text/markdown"),
        "image" => media.starts_with("image/"),
        "audio" => media.starts_with("audio/"),
        "video" => media.starts_with("video/"),
        "document" => {
            media.starts_with("text/") || media.starts_with("application/")
        },
        "binary" | "metadata" | "passthrough" => true,
        _ => false,
    }
}

fn model_requirement(step: &Value) -> Result<Option<ModelRequirement>> {
    step.get("model_requirement")
        .filter(|v| !v.is_null())
        .map(|r| serde_json::from_value(r.clone()))
        .transpose()
        .map_err(Into::into)
}

fn declared_contract(
    source: &Value,
    step: &Value,
) -> Result<IngestionContract> {
    let mut contract: IngestionContract = serde_json::from_value(
        source
            .get("ingestion")
            .context("Missing ingestion contract")?
            .clone(),
    )?;
    let required = model_requirement(step)?;
    if contract.model_requirements.is_empty() {
        contract.model_requirements.extend(required);
    } else {
        ensure!(
            contract.model_requirements == required.as_slice(),
            "Ingestion model requirement differs from the consuming block"
        );
    }
    contract.validate()?;
    let parser = text(source, "parser").unwrap_or("metadata");
    let filter = media(source)?;
    let types = contract
        .formats
        .iter()
        .map(|f| &f.media_type)
        .collect::<BTreeSet<_>>();
    ensure!(
        (contract.effects == ["store", "read"] ||
            contract.effects == ["read", "store"]) &&
            types.iter().all(|mime| accepts_parser(parser, mime)) &&
            step.pointer("/params/gol_transfer_symbol_key")
                .and_then(Value::as_str) ==
                Some(contract.symbol_key.as_str()) &&
            filter.len() == types.len() &&
            filter.iter().collect::<BTreeSet<_>>() == types &&
            text(source, "group_id").is_some_and(valid_tenant) &&
            text(source, "ingestion_block").is_some_and(name),
        "Inconsistent source ingestion constraints"
    );
    Ok(contract)
}

fn legacy_contract(
    source: &Value,
    step: &Value,
) -> Result<Option<IngestionContract>> {
    let formats = derived_formats(source)?;
    if formats.is_empty() {
        return Ok(None);
    }
    let symbol = step
        .pointer("/params/gol_transfer_symbol_key")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let owner = symbol.split_once("::").map_or("", |(id, _)| id);
    let requirements = model_requirement(step)?.into_iter().collect();
    Ok(Some(IngestionContract {
        destination: text(source, "id").context("Missing source")?.into(),
        ontology_id: owner.into(),
        symbol_key: symbol.into(),
        formats,
        max_bytes: 32 * 1024 * 1024,
        metadata: Vec::new(),
        effects: vec!["store".into(), "read".into()],
        model_requirements: requirements,
    }))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Projection {
    Draft,
    ReleaseBindings,
    Destinations,
}

impl PublishedIngestion {
    /// Return the immutable projections of upload-capable sources in this
    /// root. Older declarations without a transfer selector require
    /// hydration from the authenticated binding before they can accept a
    /// file.
    ///
    /// # Errors
    /// Rejects missing writer references, inconsistent explicit declarations
    /// and ambiguous attachments.
    pub fn from_pipeline(
        pipeline_id: &str,
        revision_id: &str,
        definition: &Value,
    ) -> Result<Vec<Self>> {
        ensure!(
            name(pipeline_id) && valid_revision(revision_id),
            "Invalid ingestion publication"
        );
        Self::project(
            pipeline_id,
            revision_id,
            definition,
            Projection::Destinations,
        )
    }

    /// Check all upload writers but return only explicitly declared GOL
    /// bindings. Legacy destinations resolve their symbols at admission.
    pub(crate) fn release_bindings(definition: &Value) -> Result<Vec<Self>> {
        Self::project("", "", definition, Projection::ReleaseBindings)
    }

    fn project(
        pipeline_id: &str,
        revision_id: &str,
        definition: &Value,
        projection: Projection,
    ) -> Result<Vec<Self>> {
        let sources = definition
            .get("sources")
            .and_then(Value::as_array)
            .context("Missing sources")?;
        let steps = definition
            .get("pipeline")
            .and_then(Value::as_array)
            .context("Missing pipeline")?;
        let mut routes = Vec::new();
        for source in sources {
            let explicit = declared(source);
            if !explicit &&
                (projection == Projection::Draft ||
                    text(source, "match_pattern").is_none())
            {
                continue;
            }
            let Some(step) = selected_step(source, steps) else {
                ensure!(
                    !explicit,
                    "Ingestion requires exactly one selected direct consumer"
                );
                continue;
            };
            let mut contract = if explicit {
                declared_contract(source, step)?
            } else if let Some(contract) = legacy_contract(source, step)? {
                contract
            } else {
                continue;
            };
            if text(source, "parser") == Some("text") {
                contract.max_bytes = contract.max_bytes.min(INLINE_TEXT_BYTES);
            }
            let Some(pattern) = text(source, "match_pattern") else {
                ensure!(!explicit, "Missing source matcher");
                continue;
            };
            if projection != Projection::Draft {
                ensure!(
                    text(source, "schema_path")
                        .is_some_and(|path| !path.trim().is_empty()),
                    "Missing ingestion writer schema path"
                );
            }
            if projection == Projection::ReleaseBindings && !explicit {
                continue;
            }
            matcher(pattern)?;
            let primary = Self {
                contract,
                group_id: text(source, "group_id").unwrap_or_default().into(),
                pipeline_id: pipeline_id.into(),
                revision_id: revision_id.into(),
                source_id: text(source, "id")
                    .context("Missing source identity")?
                    .into(),
                block_id: text(step, "step")
                    .context("Missing ingestion block")?
                    .into(),
                source_capability_id: text(source, "capability_id")
                    .map(str::to_owned),
                source_capability_version: text(source, "capability_version")
                    .map(str::to_owned),
                capability_id: text(step, "capability_id").map(str::to_owned),
                capability_version: text(step, "capability_version")
                    .map(str::to_owned),
                match_pattern: pattern.into(),
            };
            if let Some(secondary) =
                source.get("secondary_ingestion").filter(|v| !v.is_null())
            {
                let secondary: Secondary =
                    serde_json::from_value(secondary.clone())?;
                secondary.contract.validate()?;
                ensure!(
                    secondary.contract.effects == ["attach"] &&
                        secondary.contract.model_requirements.is_empty() &&
                        secondary.contract.destination !=
                            primary.contract.destination &&
                        secondary.contract.ontology_id ==
                            primary.contract.ontology_id &&
                        secondary.match_pattern != primary.match_pattern,
                    "Invalid secondary resource contract"
                );
                matcher(&secondary.match_pattern)?;
                routes.push(Self {
                    contract: secondary.contract,
                    match_pattern: secondary.match_pattern,
                    ..primary.clone()
                });
            }
            routes.push(primary);
            ensure!(routes.len() <= 256, "Too many ingestion routes");
        }
        Ok(routes)
    }

    /// A secondary resource stays available to its authorized resolver but
    /// may never initiate an Intake delivery.
    #[must_use]
    pub fn is_secondary(&self) -> bool {
        self.contract.effects == ["attach"]
    }

    /// Check the final raw key, detected media type and exact payload length.
    #[must_use]
    pub fn accepts(&self, raw_key: &str, mime: &str, size: u64) -> bool {
        let mut parts = raw_key.split('/');
        let (Some(tenant), Some("raw"), Some(group)) =
            (parts.next(), parts.next(), parts.next())
        else {
            return false;
        };
        let Some(filename) = raw_key.rsplit('/').next() else {
            return false;
        };
        valid_tenant(tenant) &&
            valid_tenant(group) &&
            (self.group_id.is_empty() || self.group_id == group) &&
            raw_key.len() <= 1024 &&
            raw_key
                .split('/')
                .all(|segment| !matches!(segment, "" | "." | "..")) &&
            self.contract.accepts(filename, mime, size) &&
            matcher(&self.match_pattern)
                .is_ok_and(|regex| regex.is_match(raw_key))
    }
}

pub(crate) fn validate_declarations(definition: &Value) -> Result<()> {
    PublishedIngestion::project("", "", definition, Projection::Draft)
        .map(drop)
}
