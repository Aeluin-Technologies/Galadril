//! Document evidence and vector profiles remain distinct from ESKG entities.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum IndexStage {
    Reading,
    Parsing,
    Extracting,
    Embedding,
    Publishing,
}

#[derive(
    Debug, Clone, Copy, Default, Deserialize, Serialize, PartialEq, Eq,
)]
#[serde(rename_all = "snake_case")]
pub enum SearchMode {
    #[default]
    Hybrid,
    Lexical,
    Semantic,
    Hipporag2,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SearchParameters {
    pub query: String,
    /// Optional exact Registry space selector. The selection grants no
    /// access.
    #[serde(default)]
    pub embedding_profile: Option<String>,
    #[serde(default)]
    pub project_id: Option<String>,
    #[serde(default)]
    pub file_ids: Vec<String>,
    /// Use only source-local statistics and exact distances for bound
    /// searches.
    #[serde(skip)]
    pub(crate) isolated: bool,
    /// Set only after the host resolves project privacy. Never client
    /// supplied.
    #[serde(skip)]
    private_project: bool,
    #[serde(default)]
    pub mime_types: Vec<String>,
    #[serde(default)]
    pub updated_after: Option<i64>,
    #[serde(default)]
    pub updated_before: Option<i64>,
    #[serde(default)]
    pub mode: SearchMode,
    #[serde(default = "default_limit")]
    pub limit: usize,
    #[serde(default)]
    pub min_similarity: Option<f64>,
    #[serde(default)]
    pub min_relevance: f64,
    #[serde(default = "include_eskg")]
    pub include_eskg: bool,
}

const fn include_eskg() -> bool {
    true
}

const fn default_limit() -> usize {
    8
}

fn identifier(value: &str, length: usize) -> bool {
    value.len() == length &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

/// A query with bounded filters and a valid retrieval configuration.
#[derive(Debug, Clone, Deserialize)]
#[serde(try_from = "SearchParameters")]
pub struct SearchInput(SearchParameters);

impl SearchInput {
    /// Validates the external query before it reaches retrieval or storage.
    ///
    /// # Errors
    ///
    /// Rejects malformed inputs, invalid filters and requests outside the
    /// supported bounds.
    pub fn parse(value: Value) -> Result<Self> {
        serde_json::from_value(value).map_err(Into::into)
    }

    /// Borrows the validated criteria for retrieval planning and SQL binding.
    pub fn parameters(&self) -> &SearchParameters {
        &self.0
    }

    /// Bind an authorized nonempty source set before planning retrieval.
    ///
    /// # Errors
    ///
    /// Rejects ambiguous caller filters, empty scopes and malformed
    /// identifiers.
    pub(crate) fn linked(
        mut self,
        documents: &std::collections::BTreeSet<String>,
        project: Option<uuid::Uuid>,
    ) -> Result<Self> {
        ensure!(
            !documents.is_empty() &&
                self.0.file_ids.is_empty() &&
                self.0.project_id.is_none(),
            "Invalid linked document scope"
        );
        self.0.file_ids.extend(documents.iter().cloned());
        self.0.project_id = project.map(|id| id.simple().to_string());
        self.0.isolated = true;
        Self::try_from(self.0)
    }

    /// Limits private projects to lexical retrieval without graph enrichment.
    pub fn restrict_to_private_project(&mut self) {
        self.0.private_project = true;
        self.restrict_to_lexical();
    }

    /// Keep the first two hits per source in relevance order. In private
    /// projects a file can bundle many separately masked records. Fill only
    /// otherwise empty slots from the same authorized candidate list, in rank
    /// order. Never expand the scope, page budget or public library exposure.
    pub(crate) fn select_page(&self, hits: &mut Vec<SearchHit>) {
        let limit = self.0.limit;
        let mut counts = std::collections::HashMap::<String, usize>::new();
        let mut deferred = Vec::new();
        let mut selected = Vec::with_capacity(limit.min(hits.len()));
        for hit in hits.drain(..) {
            let count = counts.entry(hit.source_id.clone()).or_default();
            if *count < 2 {
                *count += 1;
                selected.push(hit);
                if selected.len() == limit {
                    break;
                }
            } else if self.0.private_project && deferred.len() < limit {
                deferred.push(hit);
            }
        }
        let remaining = limit.saturating_sub(selected.len());
        selected.extend(deferred.into_iter().take(remaining));
        *hits = selected;
    }

    /// Disable graph expansion and model inference for the current search.
    pub(crate) fn restrict_to_lexical(&mut self) {
        self.0.mode = SearchMode::Lexical;
        self.0.include_eskg = false;
    }

    /// Supplies a lexical fallback when semantic retrieval has no vector.
    pub fn for_index(&self, has_vector: bool) -> std::borrow::Cow<'_, Self> {
        if self.0.mode == SearchMode::Semantic && !has_vector {
            let mut fallback = self.clone();
            fallback.0.mode = SearchMode::Lexical;
            std::borrow::Cow::Owned(fallback)
        } else {
            std::borrow::Cow::Borrowed(self)
        }
    }
}

impl TryFrom<SearchParameters> for SearchInput {
    type Error = anyhow::Error;

    fn try_from(input: SearchParameters) -> Result<Self> {
        ensure!(
            !input.query.trim().is_empty() && input.query.len() <= 2048,
            "Invalid document query"
        );
        ensure!(
            (1..=20).contains(&input.limit) &&
                input.file_ids.len() <= 128 &&
                input.mime_types.len() <= 16,
            "Document query exceeds limit"
        );
        ensure!(
            input
                .embedding_profile
                .as_deref()
                .is_none_or(|id| identifier(id, 64)),
            "Invalid document embedding profile"
        );
        ensure!(
            input
                .project_id
                .as_ref()
                .is_none_or(|id| identifier(id, 32)) &&
                input.file_ids.iter().all(|id| identifier(id, 32)),
            "Invalid document scope"
        );
        ensure!(
            input
                .mime_types
                .iter()
                .all(|mime| mime.len() <= 128 && mime.contains('/')),
            "Invalid document MIME filter"
        );
        ensure!(
            input.min_similarity.is_none_or(
                |score| score.is_finite() && (-1.0..=1.0).contains(&score)
            ) && input.min_relevance.is_finite() &&
                (0.0..=1.0).contains(&input.min_relevance),
            "Invalid document relevance threshold"
        );
        ensure!(
            input
                .updated_after
                .zip(input.updated_before)
                .is_none_or(|(first, last)| first <= last),
            "Invalid document date filter"
        );
        Ok(Self(input))
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Fact {
    pub subject: String,
    pub predicate: String,
    pub object: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Unit {
    pub id: String,
    pub ordinal: i32,
    pub text: String,
    pub start: i64,
    pub end: i64,
    pub page: Option<i32>,
    #[serde(default)]
    pub facts: Vec<Fact>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Feature {
    pub unit_id: String,
    pub ordinal: i32,
    pub embedding: Vec<f32>,
}

/// Bounds extracted relationships before embedding or persistence.
pub(crate) fn validate_extracted_facts(facts: &[Fact]) -> Result<()> {
    ensure!(
        facts.len() <= 8 &&
            facts.iter().all(|fact| {
                [&fact.subject, &fact.predicate, &fact.object]
                    .iter()
                    .all(|text| !text.trim().is_empty() && text.len() <= 1024)
            }),
        "Invalid extracted relationships"
    );
    Ok(())
}

pub fn validate_index(
    source: &str,
    units: &[Unit],
    features: &[Feature],
) -> Result<()> {
    ensure!(
        identifier(source, 32) &&
            !units.is_empty() &&
            units.len() <= 32 &&
            features.len() <= 288,
        "Indexing batch exceeds limit"
    );
    let mut ids = std::collections::HashSet::with_capacity(units.len());
    for unit in units {
        ensure!(
            identifier(&unit.id, 64) &&
                ids.insert(unit.id.as_str()) &&
                (0..2048).contains(&unit.ordinal),
            "Invalid evidence identifier"
        );
        ensure!(
            !unit.text.trim().is_empty() &&
                unit.text.len() <= 16384 &&
                unit.start >= 0 &&
                unit.end.checked_sub(unit.start) ==
                    i64::try_from(unit.text.chars().count()).ok() &&
                unit.page.is_none_or(|page| (1..=1000).contains(&page)),
            "Invalid evidence span"
        );
        validate_extracted_facts(&unit.facts)?;
    }
    let mut dimension = None;
    let mut positions =
        std::collections::HashSet::with_capacity(features.len());
    for feature in features {
        let unit = units.iter().find(|unit| unit.id == feature.unit_id);
        ensure!(
            unit.is_some() &&
                positions
                    .insert((feature.unit_id.as_str(), feature.ordinal)) &&
                (feature.ordinal == -1 ||
                    usize::try_from(feature.ordinal)
                        .ok()
                        .is_some_and(|ordinal| unit.is_some_and(
                            |unit| ordinal < unit.facts.len()
                        ))),
            "Vector has no matching evidence"
        );
        let size = feature.embedding.len();
        ensure!(
            (1..=4096).contains(&size) &&
                dimension.is_none_or(|expected| expected == size),
            "Incompatible vector dimensions"
        );
        dimension = Some(size);
        let norm: f64 = feature
            .embedding
            .iter()
            .map(|value| f64::from(*value).powi(2))
            .sum();
        ensure!(
            feature.embedding.iter().all(|value| value.is_finite()) &&
                norm.is_finite() &&
                norm > 1e-12,
            "Invalid evidence vector"
        );
    }
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SearchHit {
    pub file: crate::domain::pengolo::Record,
    pub source_id: String,
    pub source_checksum: String,
    pub unit_id: String,
    pub filename: String,
    pub mime: String,
    pub text: String,
    pub page: Option<i32>,
    pub start: i64,
    pub end: i64,
    pub similarity: Option<f64>,
    pub relevance: Option<f64>,
    pub rank_score: f64,
    pub graph_score: Option<f64>,
    pub facts: Vec<Fact>,
    #[serde(default)]
    pub eskg_refs: Vec<GraphReference>,
}

impl SearchHit {
    /// Checks the indexed checksum and published projection against the live
    /// authoritative file. Revisions of unrelated file metadata may change.
    pub(crate) fn matches_live_source(
        &self,
        live: &crate::domain::pengolo::Record,
    ) -> bool {
        const PUBLISHED_REVISION: &str = "/retrieval/revision";
        let indexed_revision = self
            .file
            .data
            .pointer(PUBLISHED_REVISION)
            .and_then(Value::as_str);

        live.id == self.source_id &&
            self.file.id == self.source_id &&
            live.data.get("checksum").and_then(Value::as_str) ==
                Some(self.source_checksum.as_str()) &&
            indexed_revision.is_some_and(|revision| {
                !revision.is_empty() &&
                    live.data
                        .pointer(PUBLISHED_REVISION)
                        .and_then(Value::as_str) ==
                        Some(revision)
            })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct GraphReference {
    pub entity_id: String,
    pub event_id: String,
    pub state_type: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SearchPage {
    pub hits: Vec<SearchHit>,
    pub warnings: Vec<String>,
    pub lexical_backend: String,
    pub embedding_profile: Option<String>,
    pub reranker_profile: Option<String>,
    pub engine: String,
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn search_evidence_rejects_replaced_published_revision_with_same_checksum()
    {
        let file = crate::domain::pengolo::Record {
            id: "fixture".into(),
            owner_id: "reader".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 1,
            data: json!({"checksum": "fixture-checksum", "retrieval": {"revision": "published-a"}}),
        };
        let hit = SearchHit {
            file: file.clone(),
            source_id: file.id.clone(),
            source_checksum: "fixture-checksum".into(),
            unit_id: "seed".into(),
            filename: "fixture.txt".into(),
            mime: "text/plain".into(),
            text: "appeal".into(),
            page: None,
            start: 0,
            end: 6,
            similarity: None,
            relevance: None,
            rank_score: 0.0,
            graph_score: None,
            facts: Vec::new(),
            eskg_refs: Vec::new(),
        };

        assert!(hit.matches_live_source(&file));

        let mut live = file;
        live.revision += 1;
        assert!(hit.matches_live_source(&live));
        live.data = json!({"checksum": "fixture-checksum", "retrieval": {"revision": "published-b"}});
        assert!(!hit.matches_live_source(&live));
        live.data = json!({"checksum": "fixture-checksum"});
        assert!(!hit.matches_live_source(&live));
        live.data = json!({"checksum": "changed", "retrieval": {"revision": "published-a"}});
        assert!(!hit.matches_live_source(&live));
        live.data = json!({"checksum": "fixture-checksum", "retrieval": {"revision": "published-a"}});
        live.id = "different-file".into();
        assert!(!hit.matches_live_source(&live));
    }

    #[test]
    fn index_fallback_only_changes_semantic_search_without_a_vector()
    -> Result<()> {
        let semantic =
            SearchInput::parse(json!({"query":"charte","mode":"semantic"}))?;
        assert!(std::ptr::eq(
            semantic.for_index(true).as_ref(),
            &raw const semantic
        ));
        let fallback = semantic.for_index(false);
        assert_eq!(fallback.parameters().mode, SearchMode::Lexical);
        assert_eq!(semantic.parameters().mode, SearchMode::Semantic);

        let hybrid =
            SearchInput::parse(json!({"query":"charte","mode":"hybrid"}))?;
        assert!(std::ptr::eq(
            hybrid.for_index(false).as_ref(),
            &raw const hybrid
        ));
        Ok(())
    }

    #[test]
    fn isolated_ranking_requires_server_bound_nonempty_links() -> Result<()> {
        let documents = std::collections::BTreeSet::from(["a".repeat(32)]);
        let input =
            SearchInput::parse(json!({"query":"x", "mode":"semantic"}))?;
        assert!(!input.parameters().isolated);
        assert!(input.clone().linked(&Default::default(), None).is_err());
        let scoped = input.linked(&documents, None)?;
        assert!(scoped.for_index(false).parameters().isolated);
        assert_eq!(scoped.parameters().file_ids, vec!["a".repeat(32)]);
        assert!(
            SearchInput::parse(json!({"query":"x","isolated":true})).is_err()
        );
        Ok(())
    }

    #[test]
    fn search_scope_cannot_supply_tenant_or_expand_its_source_filters()
    -> anyhow::Result<()> {
        let valid = SearchInput::parse(
            json!({"query":"irrégularité", "mode":"hipporag2", "limit":8,"minSimilarity":0.4}),
        )?;
        assert_eq!(valid.parameters().limit, 8);
        for invalid in [
            json!({"query":"x","tenant":"another"}),
            json!({"query":"x","embeddingProfile":"not-a-profile"}),
            json!({"query":"x","embeddingProfile":"F".repeat(64)}),
            json!({"query":"x","limit":1000}),
            json!({"query":"x","fileIds":["../secret"]}),
            json!({"query":"x","minSimilarity":2.0}),
            json!({"query":" "}),
        ] {
            assert!(
                serde_json::from_value::<SearchInput>(invalid.clone())
                    .is_err()
            );
            assert!(SearchInput::parse(invalid).is_err());
        }
        Ok(())
    }

    #[test]
    fn indexing_rejects_unbounded_or_blank_extracted_facts()
    -> anyhow::Result<()> {
        let fact = Fact {
            subject: "source".into(),
            predicate: "supports".into(),
            object: "claim".into(),
        };
        validate_extracted_facts(&vec![fact.clone(); 8])?;
        assert!(validate_extracted_facts(&vec![fact.clone(); 9]).is_err());
        assert!(
            validate_extracted_facts(&[Fact {
                object: " ".into(),
                ..fact
            }])
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn indexed_vectors_require_one_finite_nonzero_dimension_and_exact_provenance()
    -> anyhow::Result<()> {
        let source = "a".repeat(32);
        let units = vec![Unit {
            id: "b".repeat(64),
            ordinal: 0,
            text: "proof".into(),
            start: 0,
            end: 5,
            page: Some(2),
            facts: Vec::new(),
        }];
        let mut features = vec![Feature {
            unit_id: "b".repeat(64),
            ordinal: -1,
            embedding: vec![1.0, 0.0],
        }];
        validate_index(&source, &units, &features)?;
        features
            .first_mut()
            .ok_or_else(|| anyhow::anyhow!("Missing fixture"))?
            .embedding = vec![f32::NAN, 0.0];
        assert!(validate_index(&source, &units, &features).is_err());
        features
            .first_mut()
            .ok_or_else(|| anyhow::anyhow!("Missing fixture"))?
            .embedding = vec![0.0, 0.0];
        assert!(validate_index(&source, &units, &features).is_err());
        Ok(())
    }
}
