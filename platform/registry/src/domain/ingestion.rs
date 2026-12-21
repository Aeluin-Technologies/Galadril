//! Published upload constraints. Neither a projection nor its digest grants
//! access.

mod documents;
mod publication;

use std::collections::BTreeSet;

use anyhow::{Result, ensure};
pub(crate) use documents::approved_document_digest;
pub use documents::{DOCUMENT_ONTOLOGY, DOCUMENT_PATH, DOCUMENT_SOURCE};
pub use publication::PublishedIngestion;
pub(crate) use publication::validate_declarations;
use serde::{Deserialize, Serialize};

use super::models::{ModelRequirement, name};

/// One canonical media type and its permitted filename suffixes.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct IngestionFormat {
    /// Lowercase type/subtype without transport parameters.
    pub media_type: String,
    /// Lowercase extensions without a leading dot.
    pub extensions: Vec<String>,
}

/// Host-reviewed configuration bound to a published GOL symbol.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct IngestionContract {
    /// Logical destination, independent of physical storage.
    pub destination: String,
    /// Package owner checked against the exact deployed GOL binding.
    pub ontology_id: String,
    /// Qualified GOL symbol in the authorized publication.
    pub symbol_key: String,
    /// Formats admitted after independent content inspection.
    pub formats: Vec<IngestionFormat>,
    /// Exclusive of transport overhead, inclusive of the last payload byte.
    pub max_bytes: u64,
    /// Required document metadata, distinct from security attributes.
    #[serde(default)]
    pub metadata: Vec<String>,
    /// Requested processing effects. Each needs its own live authorization.
    #[serde(default)]
    pub effects: Vec<String>,
    /// Logical model requests, never provider addresses or credentials.
    #[serde(default)]
    pub model_requirements: Vec<ModelRequirement>,
}

fn distinct(values: &[String]) -> bool {
    values.len() <= 32 &&
        values.iter().all(|v| name(v)) &&
        values.iter().collect::<BTreeSet<_>>().len() == values.len()
}

fn metadata_field(field: &str) -> bool {
    matches!(
        field,
        "filename" |
            "size" |
            "media_type" |
            "sha256" |
            "title" |
            "description" |
            "language" |
            "author" |
            "date" |
            "category" |
            "tags"
    ) || field.strip_prefix("custom.").is_some_and(name)
}

pub(crate) fn valid_media_type(mime: &str) -> bool {
    let token = |s: &str| {
        !s.is_empty() &&
            s.bytes().all(|b| {
                b.is_ascii_lowercase() ||
                    b.is_ascii_digit() ||
                    matches!(b, b'.' | b'-' | b'+' | b'_')
            })
    };
    mime.len() <= 128 &&
        mime.split_once('/')
            .is_some_and(|(a, b)| token(a) && token(b))
}

impl IngestionContract {
    /// Check declared formats, metadata and delivery limits at admission.
    ///
    /// # Errors
    /// Rejects unbounded, ambiguous or control-bearing declarations.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            name(&self.destination) &&
                name(&self.ontology_id) &&
                self.symbol_key
                    .split_once("::")
                    .is_some_and(|(owner, symbol)| owner ==
                        self.ontology_id &&
                        name(symbol)) &&
                (1..=32 * 1024 * 1024).contains(&self.max_bytes),
            "Invalid ingestion destination"
        );
        ensure!(
            distinct(&self.metadata) &&
                self.metadata.iter().all(|key| metadata_field(key)) &&
                distinct(&self.effects) &&
                (!self.effects.iter().any(|effect| effect == "attach") ||
                    self.effects == ["attach"]) &&
                self.model_requirements.len() <= 32 &&
                self.model_requirements
                    .iter()
                    .map(|r| &r.slot)
                    .collect::<BTreeSet<_>>()
                    .len() ==
                    self.model_requirements.len(),
            "Invalid ingestion fields"
        );
        let mut media = BTreeSet::new();
        let mut extensions = BTreeSet::new();
        ensure!(
            (1..=16).contains(&self.formats.len()) &&
                self.formats.iter().all(|format| {
                    valid_media_type(&format.media_type) &&
                        media.insert(&format.media_type) &&
                        (1..=16).contains(&format.extensions.len()) &&
                        format.extensions.iter().all(|ext| {
                            (1..=16).contains(&ext.len()) &&
                                ext.bytes().all(|b| {
                                    b.is_ascii_lowercase() ||
                                        b.is_ascii_digit()
                                }) &&
                                extensions.insert(ext)
                        })
                }),
            "Invalid or ambiguous ingestion format"
        );
        Ok(())
    }

    /// Intersect a verified file with this contract. Its content must already
    /// have been classified independently of its name and request headers.
    #[must_use]
    pub fn accepts(&self, filename: &str, mime: &str, size: u64) -> bool {
        if self.validate().is_err() ||
            !(1..=self.max_bytes).contains(&size) ||
            !(1..=256).contains(&filename.len()) ||
            filename.starts_with('.') ||
            filename.contains(['/', '\\']) ||
            filename.chars().any(char::is_control) ||
            filename.trim() != filename
        {
            return false;
        }
        let Some(format) = self.formats.iter().find(|f| f.media_type == mime)
        else {
            return false;
        };
        match filename.rsplit_once('.') {
            None => self.effects == ["attach"],
            Some((_, ext)) => format
                .extensions
                .iter()
                .any(|suffix| suffix.eq_ignore_ascii_case(ext)),
        }
    }
}
