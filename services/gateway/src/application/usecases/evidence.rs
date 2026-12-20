//! Evidence becomes model input only after live authorization of its canonical
//! event.

use std::collections::HashMap;
use std::sync::Weak;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::authorization::{Permission, QueryContext};
use super::search::SearchService;
use crate::application::ports::conversation_agent::{
    ConversationAgent, DocumentOperation,
};
use crate::domain::evidence::{EvidenceFilter, EvidencePage, EvidenceRow};

pub struct EvidenceRequest<'a> {
    pub filter: EvidenceFilter,
    pub query: Option<&'a str>,
    pub limit: usize,
    pub after: Option<&'a str>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Cursor {
    scope: String,
    offset: u32,
}

#[derive(Deserialize)]
struct Ranking {
    passages: Vec<Ranked>,
    engine: String,
    #[serde(default)]
    warnings: Vec<String>,
}
#[derive(Deserialize)]
struct Ranked {
    id: String,
    score: f64,
}

impl Ranking {
    /// Validates all external hits before applying scores to authorized rows.
    fn apply(
        self,
        candidates: &mut Vec<EvidenceRow>,
    ) -> Result<(String, Vec<String>)> {
        ensure!(
            self.passages.len() <= candidates.len() &&
                self.warnings.len() <= 8 &&
                self.engine.len() <= 128,
            "Invalid evidence ranking"
        );

        let mut scores = HashMap::with_capacity(self.passages.len());
        for hit in self.passages {
            ensure!(
                hit.score.is_finite() &&
                    candidates.iter().any(|row| row.unit_id == hit.id) &&
                    scores.insert(hit.id, hit.score).is_none(),
                "Unbound evidence ranking"
            );
        }

        candidates.retain_mut(|row| {
            let Some(score) = scores.get(&row.unit_id) else {
                return false;
            };
            row.score = *score;
            true
        });
        candidates.sort_by(|left, right| {
            right
                .score
                .total_cmp(&left.score)
                .then_with(|| left.unit_id.cmp(&right.unit_id))
        });
        Ok((self.engine, self.warnings))
    }
}

impl SearchService {
    /// A weak reference avoids the Scribe -> tools -> search ownership cycle.
    pub fn set_evidence_runtime(
        &self,
        agent: Weak<dyn ConversationAgent>,
    ) -> Result<()> {
        self.memory.set(agent).map_err(|_| {
            anyhow::anyhow!("Evidence runtime already configured")
        })
    }

    #[tracing::instrument(skip_all)]
    pub async fn evidence(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        request: EvidenceRequest<'_>,
    ) -> Result<EvidencePage> {
        let EvidenceRequest {
            filter,
            query,
            limit,
            after,
        } = request;
        let filter = filter.validated()?;
        let query = query.map(str::trim).filter(|value| !value.is_empty());
        ensure!(
            (1..=50).contains(&limit) &&
                query.is_none_or(|text| text.len() <= 2048),
            "Invalid evidence bounds"
        );
        let profile = if query.is_some() {
            self.evidence_profile(tenant, user, context).await?
        } else {
            None
        };
        let scope = format!(
            "{:x}",
            Sha256::digest(serde_json::to_vec(&(
                tenant,
                user,
                &filter,
                query,
                profile.as_ref().map(|p| p.space_id())
            ))?)
        );
        let mut offset = match after {
            None => 0,
            Some(value) => {
                ensure!(value.len() <= 1024, "Invalid evidence cursor");
                let cursor: Cursor =
                    serde_json::from_slice(&URL_SAFE_NO_PAD.decode(value)?)?;
                ensure!(
                    cursor.scope == scope && cursor.offset <= 1_000_000,
                    "Invalid evidence cursor"
                );
                cursor.offset
            },
        };
        for (kind, selector) in [
            ("pengolo_file", filter.fields().document_id.as_deref()),
            ("ontology", filter.fields().ontology_id.as_deref()),
        ] {
            if let Some(id) = selector {
                ensure!(
                    self.auth
                        .is_authorized(
                            user,
                            tenant,
                            Permission::View,
                            kind,
                            id,
                            Some(context)
                        )
                        .await?,
                    "Evidence selector unavailable"
                );
            }
        }
        let mut items = Vec::with_capacity(limit);
        let mut scanned = 0usize;
        let mut exhausted = false;
        while items.len() < limit && scanned < 256 {
            let candidates = self
                .store
                .evidence_page(tenant, &filter, query, offset, 32)
                .await?;
            if candidates.is_empty() {
                exhausted = true;
                break;
            }
            ensure!(candidates.len() <= 32, "Invalid evidence batch");
            let batch_len = candidates.len();
            let mut consumed = 0usize;
            for row in candidates {
                offset = offset
                    .checked_add(1)
                    .context("Evidence cursor overflow")?;
                scanned += 1;
                consumed += 1;
                if self
                    .auth
                    .is_authorized(
                        user,
                        tenant,
                        Permission::View,
                        "event",
                        &row.event_id,
                        Some(context),
                    )
                    .await?
                {
                    items.push(row);
                }
                if items.len() == limit || scanned == 256 {
                    break;
                }
            }
            if batch_len < 32 && consumed == batch_len {
                exhausted = true;
                break;
            }
        }
        let mut engine = "chronology".to_owned();
        let mut warnings = Vec::new();
        if query.is_some() && profile.is_none() {
            warnings.push("embeddings_unavailable".into());
        }
        if let (Some(query), Some(profile)) = (query, profile.as_ref()) &&
            !items.is_empty()
        {
            let agent = self
                .memory
                .get()
                .and_then(Weak::upgrade)
                .context("Evidence ranking unavailable")?;
            let passages: Vec<Value> = items
                .iter()
                .map(|row| {
                    json!({
                        "id": row.unit_id,
                        "text": row.text,
                        "dense_score": 0.,
                        "facts": row.facts,
                    })
                })
                .collect();
            let facts: Vec<Value> = items
                .iter()
                .flat_map(|row| {
                    row.facts.iter().enumerate().map(|(ordinal, fact)| {
                        json!({
                            "passage_id": row.unit_id,
                            "ordinal": ordinal,
                            "fact": fact,
                            "similarity": 0.,
                        })
                    })
                })
                .take(64)
                .collect();
            let request = json!({
                "query": query,
                "passages": passages,
                "facts": facts,
                "strategy": "hipporag2",
                "embedding_profile": profile,
                "min_relevance": 0,
            });
            let ranked: Ranking = serde_json::from_value(
                agent
                    .tenant_document_operation(
                        tenant,
                        DocumentOperation::Rank,
                        request,
                    )
                    .await?,
            )?;
            (engine, warnings) = ranked.apply(&mut items)?;

            // A grant can change while the external ranker is running.
            let mut current = Vec::with_capacity(items.len());
            for row in items {
                if self
                    .auth
                    .is_authorized(
                        user,
                        tenant,
                        Permission::View,
                        "event",
                        &row.event_id,
                        Some(context),
                    )
                    .await?
                {
                    current.push(row);
                }
            }
            self.approved_for(tenant,user,context,profile,crate::application::ports::embedding_profiles::EmbeddingUse::Document).await?;
            items = current;
        }
        tracing::debug!(
            event.name = "evidence.query.completed",
            returned = items.len(),
            scanned,
            ranked = profile.is_some()
        );
        let after = if exhausted || offset > 1_000_000 {
            None
        } else {
            Some(
                URL_SAFE_NO_PAD
                    .encode(serde_json::to_vec(&Cursor { scope, offset })?),
            )
        };
        Ok(EvidencePage {
            items,
            after,
            engine,
            warnings,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn candidates() -> Vec<EvidenceRow> {
        ["unit-b", "unit-a"]
            .into_iter()
            .map(|unit_id| EvidenceRow {
                source_id: "mail".into(),
                event_id: "event".into(),
                event_time_ms: 1,
                unit_id: unit_id.into(),
                title: String::new(),
                text: String::new(),
                metadata: Value::Null,
                facts: vec![],
                score: 0.,
            })
            .collect()
    }

    #[test]
    fn ranking_rejects_duplicate_unknown_and_nonfinite_hits() {
        for hits in [
            [("unit-a", 1.), ("unit-a", 0.5)],
            [("unit-a", 1.), ("unknown", 0.5)],
            [("unit-a", 1.), ("unit-b", f64::NAN)],
        ] {
            let ranking = Ranking {
                passages: hits
                    .into_iter()
                    .map(|(id, score)| Ranked {
                        id: id.into(),
                        score,
                    })
                    .collect(),
                engine: "ranking".into(),
                warnings: vec![],
            };
            assert!(ranking.apply(&mut candidates()).is_err());
        }
    }

    #[test]
    fn ranking_preserves_deterministic_order_for_equal_scores() -> Result<()> {
        let mut rows = candidates();
        let ranking = Ranking {
            passages: vec![
                Ranked {
                    id: "unit-b".into(),
                    score: 0.5,
                },
                Ranked {
                    id: "unit-a".into(),
                    score: 0.5,
                },
            ],
            engine: "ranking".into(),
            warnings: vec![],
        };

        ranking.apply(&mut rows)?;
        assert_eq!(
            rows.iter()
                .map(|row| row.unit_id.as_str())
                .collect::<Vec<_>>(),
            ["unit-a", "unit-b"]
        );
        assert!(rows.iter().all(|row| row.score == 0.5));
        Ok(())
    }
}
