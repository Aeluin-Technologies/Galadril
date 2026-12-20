//! The host package and projection are upgraded together. A historical
//! publication cannot acquire permissions from a different installed bundle.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use serde::Deserialize;
use sha2::{Digest, Sha256};

use super::{IngestionContract, IngestionFormat};
use crate::domain::gol::{GolFile, source_digest};

/// Reserved operator package for document destinations independent of
/// pipelines.
pub const DOCUMENT_ONTOLOGY: &str = "galadril.ingestion";
/// Path bound into the approved package digest.
pub const DOCUMENT_PATH: &str = "ingestion.gol";
/// Exact source to install through the regular save, validate and publish
/// APIs.
pub const DOCUMENT_SOURCE: &str =
    include_str!("../../../../../infrastructure/gol/ingestion.gol");
const PROJECTION: &[u8] =
    include_bytes!("../../../../../infrastructure/gol/ingestion.json");

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Projection {
    destinations: BTreeMap<String, String>,
    formats: Vec<IngestionFormat>,
    max_bytes: u64,
    metadata: Vec<String>,
    effects: Vec<String>,
}

impl IngestionContract {
    /// Obtain the approved deployment projection. Exposure requires the
    /// matching active package and a fresh authority check per target.
    ///
    /// # Errors
    /// Rejects mismatched deployment files and malformed declarations.
    pub fn documents() -> Result<Vec<Self>> {
        ensure!(
            DOCUMENT_SOURCE.starts_with(&format!(
                "// Registry projection SHA-256 {:x}\n",
                Sha256::digest(PROJECTION)
            )),
            "Document projection mismatch"
        );
        let projection: Projection = serde_json::from_slice(PROJECTION)?;
        projection
            .destinations
            .into_iter()
            .map(|(destination, entity)| {
                let contract = Self {
                    destination,
                    ontology_id: DOCUMENT_ONTOLOGY.into(),
                    symbol_key: format!("{DOCUMENT_ONTOLOGY}::{entity}"),
                    formats: projection.formats.clone(),
                    max_bytes: projection.max_bytes,
                    metadata: projection.metadata.clone(),
                    effects: projection.effects.clone(),
                    model_requirements: Vec::new(),
                };
                contract.validate()?;
                Ok(contract)
            })
            .collect()
    }
}

pub(crate) fn approved_document_digest() -> Result<String> {
    IngestionContract::documents()?;
    source_digest(&[GolFile {
        path: DOCUMENT_PATH.into(),
        text: DOCUMENT_SOURCE.into(),
    }])
}
