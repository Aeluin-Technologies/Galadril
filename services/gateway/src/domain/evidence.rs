//! Pipeline evidence keeps chronology, source identity and query bounds
//! explicit.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct EvidenceFilter {
    pub from_ms: i64,
    pub until_ms: i64,
    pub originator: Option<String>,
    pub participant: Option<String>,
    pub correlation_id: Option<String>,
    pub document_id: Option<String>,
    pub ontology_id: Option<String>,
}

/// Evidence selectors and period accepted by the search store.
#[derive(Debug, Serialize)]
#[serde(transparent)]
pub struct ValidatedEvidenceFilter(EvidenceFilter);

impl ValidatedEvidenceFilter {
    /// Borrows the normalized fields for authorization and query binding.
    pub fn fields(&self) -> &EvidenceFilter {
        &self.0
    }
}

impl EvidenceFilter {
    /// Validates a bounded time window and normalizes its owned selectors.
    ///
    /// # Errors
    ///
    /// Returns an error if the period, a selector, or an identity is invalid.
    pub fn validated(mut self) -> Result<ValidatedEvidenceFilter> {
        ensure!(
            self.from_ms >= 0 &&
                self.until_ms > self.from_ms &&
                self.until_ms - self.from_ms <= 100 * 366 * 86400000_i64,
            "Invalid evidence period"
        );
        for text in [
            &mut self.originator,
            &mut self.participant,
            &mut self.correlation_id,
            &mut self.document_id,
            &mut self.ontology_id,
        ]
        .into_iter()
        .flatten()
        {
            let without_leading_space = text.trim_start();
            let start = text.len() - without_leading_space.len();
            let trimmed = without_leading_space.trim_end();
            ensure!(
                !trimmed.is_empty() &&
                    text.len() <= 998 &&
                    !text.chars().any(char::is_control),
                "Invalid evidence filter"
            );
            text.truncate(start + trimmed.len());
            drop(text.drain(..start));
        }
        for identity in [&mut self.originator, &mut self.participant]
            .into_iter()
            .flatten()
        {
            ensure!(
                identity.len() <= 320 &&
                    identity.bytes().all(|byte| byte.is_ascii_graphic()),
                "Invalid evidence identity"
            );
            identity.make_ascii_lowercase();
        }
        Ok(ValidatedEvidenceFilter(self))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct EvidenceFact {
    pub subject: String,
    pub predicate: String,
    pub object: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct EvidenceRow {
    pub source_id: String,
    pub event_id: String,
    pub event_time_ms: i64,
    /// Full precision for the storage cursor only.
    #[serde(skip)]
    pub event_time_us: i64,
    pub unit_id: String,
    pub title: String,
    pub text: String,
    pub metadata: Value,
    pub facts: Vec<EvidenceFact>,
    #[serde(default)]
    pub score: f64,
}

/// Only an authorized continuation may cross the request boundary.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
enum EvidenceBinding {
    Projection([u8; 32]),
    #[serde(skip)]
    PrivateScan,
}

/// Exclusive position in the tenant's complete storage order.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvidencePosition {
    /// UTC microseconds, including ties at millisecond precision.
    pub micros: i64,
    /// Source namespace of the unit.
    pub source: String,
    /// Canonical authorized event.
    pub event: String,
    /// Evidence unit within that event.
    pub unit: String,
    /// Binding to the exact public projection before request-specific
    /// ranking.
    binding: EvidenceBinding,
}

impl EvidencePosition {
    /// Advance within this scan even if a discarded record is edited or
    /// removed. This key is never serializable as a client continuation.
    pub fn scan_past(row: &EvidenceRow) -> Self {
        Self {
            micros: row.event_time_us,
            source: row.source_id.clone(),
            event: row.event_id.clone(),
            unit: row.unit_id.clone(),
            binding: EvidenceBinding::PrivateScan,
        }
    }

    /// A client continuation must still resolve to its exact visible row.
    pub fn requires_anchor(&self) -> bool {
        matches!(self.binding, EvidenceBinding::Projection(_))
    }
}

impl TryFrom<&EvidenceRow> for EvidencePosition {
    type Error = serde_json::Error;

    fn try_from(row: &EvidenceRow) -> Result<Self, Self::Error> {
        let mut digest = Sha256::new();
        serde_json::to_writer(
            &mut digest,
            &(
                "eskg/evidence/v1",
                &row.title,
                &row.text,
                &row.metadata,
                &row.facts,
            ),
        )?;
        Ok(Self {
            binding: EvidenceBinding::Projection(digest.finalize().into()),
            ..Self::scan_past(row)
        })
    }
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct EvidencePage {
    pub items: Vec<EvidenceRow>,
    pub after: Option<String>,
    pub engine: String,
    pub warnings: Vec<String>,
}
