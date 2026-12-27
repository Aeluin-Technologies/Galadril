//! Evidence becomes model input only after live authorization of its canonical
//! event.

use std::collections::HashMap;
use std::sync::Weak;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::authorization::{Authorization, Permission, QueryContext};
use super::search::SearchService;
use crate::application::ports::conversation_agent::{
    ConversationAgent, DocumentOperation,
};
use crate::domain::evidence::{
    EvidenceFilter, EvidencePage, EvidencePosition, EvidenceRow,
    ValidatedEvidenceFilter,
};

pub struct EvidenceRequest<'a> {
    pub filter: EvidenceFilter,
    pub query: Option<&'a str>,
    pub limit: usize,
    pub after: Option<&'a str>,
}

use super::vault::envelope::{self, VaultKey};

/// Keep hidden scan positions and discarded ranking inputs private. A
/// restart or replica change invalidates this ephemeral continuation.
fn cursor_key() -> Result<&'static VaultKey> {
    static KEY: std::sync::LazyLock<Result<VaultKey>> =
        std::sync::LazyLock::new(VaultKey::generate);
    KEY.as_ref()
        .map_err(|_| anyhow::anyhow!("Evidence cursor unavailable"))
}

// Three 256-character keys can take 4,608 bytes after JSON escaping.
// Include the projection, AEAD envelope and base64 expansion in the bound.
const MAX_CURSOR_BYTES: usize = 8192;

fn open_cursor(scope: &str, value: &str) -> Result<EvidencePosition> {
    ensure!(value.len() <= MAX_CURSOR_BYTES, "Invalid evidence cursor");
    let bytes = envelope::open(
        &cursor_key()?.expand()?,
        scope.as_bytes(),
        URL_SAFE_NO_PAD.decode(value)?,
    )?;
    Ok(serde_json::from_slice(&bytes)?)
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

/// Every event offered to the ranker can affect another event's score.
/// Retain the full candidate slice until this check succeeds.
struct EvidenceAccess<'a> {
    auth: &'a dyn Authorization,
    tenant: &'a str,
    user: &'a str,
    context: &'a QueryContext,
    filter: &'a EvidenceFilter,
}

impl EvidenceAccess<'_> {
    async fn visible(&self, kind: &str, id: &str) -> Result<bool> {
        self.auth
            .is_authorized(
                self.user,
                self.tenant,
                Permission::View,
                kind,
                id,
                Some(self.context),
            )
            .await
    }

    async fn check_selectors(&self) -> Result<()> {
        for (kind, selector) in [
            ("pengolo_file", self.filter.document_id.as_deref()),
            ("ontology", self.filter.ontology_id.as_deref()),
        ] {
            if let Some(id) = selector {
                ensure!(
                    self.visible(kind, id).await?,
                    "Evidence selector unavailable"
                );
            }
        }
        Ok(())
    }

    /// Probe private keys under a finite deadline. Only authorized positions
    /// consume the page budget. No transaction spans a policy RPC.
    async fn select(
        &self,
        store: &dyn crate::application::ports::search_store::SearchStore,
        filter: &ValidatedEvidenceFilter,
        query: Option<&str>,
        resume: Option<&EvidencePosition>,
        limit: usize,
    ) -> Result<(Vec<EvidencePosition>, Option<String>)> {
        let mut cursor = resume.cloned();
        let mut selected = Vec::with_capacity(limit);
        loop {
            let keys = store
                .evidence_keys(self.tenant, filter, query, cursor.as_ref(), 32)
                .await?;
            ensure!(keys.len() <= 32, "Invalid evidence batch");
            let more = keys.len() == 32;
            if more {
                ensure!(
                    keys.last() != cursor.as_ref(),
                    "Evidence query unavailable"
                );
                cursor = keys.last().cloned();
            }
            for key in keys {
                ensure!(
                    !key.requires_anchor(),
                    "Invalid private evidence key"
                );
                if self.visible("event", &key.event).await? {
                    if selected.len() == limit {
                        return Ok((selected, Some(key.event)));
                    }
                    selected.push(key);
                }
            }
            if !more {
                return Ok((selected, None));
            }
            tokio::task::yield_now().await;
        }
    }

    async fn recheck(&self, inputs: &[&str]) -> Result<()> {
        self.check_selectors().await?;
        for input in inputs {
            ensure!(
                self.visible("event", input).await?,
                "Evidence authorization changed"
            );
        }
        Ok(())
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
                &profile,
                (
                    context.mfa_verified,
                    &context.entity_id,
                    &context.modality,
                    &context.state_type,
                    &context.gis_zone,
                    &context.role,
                    &context.region,
                    context.internal_device,
                    context.hour_utc,
                ),
            ))?)
        );
        let resume = after
            .map(|value| open_cursor(&scope, value))
            .transpose()
            .map_err(|_| anyhow::anyhow!("Invalid evidence cursor"))?;
        let access = EvidenceAccess {
            auth: self.auth.as_ref(),
            tenant,
            user,
            context,
            filter: filter.fields(),
        };
        access.check_selectors().await?;
        if let Some(position) = &resume {
            ensure!(
                access.visible("event", &position.event).await?,
                "Evidence authorization changed"
            );
        }
        let deadline =
            tokio::time::Instant::now() + std::time::Duration::from_secs(15);
        let (selected, lookahead) = tokio::time::timeout_at(
            deadline,
            access.select(
                self.store.as_ref(),
                &filter,
                query,
                resume.as_ref(),
                limit,
            ),
        )
        .await
        .context("Evidence query unavailable")??;
        let controls = resume
            .iter()
            .chain(&selected)
            .map(|pos| pos.event.as_str())
            .chain(lookahead.as_deref())
            .collect::<Vec<_>>();
        let mut items = tokio::time::timeout_at(deadline, async {
            access.recheck(&controls).await?;
            self.store
                .evidence_rows(tenant, &filter, query, &selected)
                .await
        })
        .await
        .context("Evidence query unavailable")??;
        ensure!(
            items.len() == selected.len() &&
                items.iter().zip(&selected).all(|(item, key)| {
                    &EvidencePosition::scan_past(item) == key
                }),
            "Evidence query unavailable"
        );
        // Chronological continuation is independent of reranking, removed
        // candidates, and the number of hidden rows visited in storage.
        let after = if lookahead.is_some() {
            let position = EvidencePosition::try_from(
                items.last().context("Missing evidence anchor")?,
            )?;
            let payload = secrecy::zeroize::Zeroizing::new(
                serde_json::to_vec(&position)?,
            );
            let encoded = URL_SAFE_NO_PAD.encode(envelope::seal(
                &cursor_key()?.expand()?,
                scope.as_bytes(),
                &payload,
            )?);
            ensure!(
                encoded.len() <= MAX_CURSOR_BYTES,
                "Evidence query unavailable"
            );
            Some(encoded)
        } else {
            None
        };
        let mut engine = "chronology".to_owned();
        let mut warnings = Vec::new();
        if query.is_some() && profile.is_none() {
            warnings.push("embeddings_unavailable".into());
        }
        if let (Some(query), Some(profile)) = (query, profile.as_ref()) &&
            !items.is_empty()
        {
            let mut ids = std::collections::BTreeSet::new();
            ensure!(
                items.iter().all(|row| ids.insert(row.unit_id.as_str())),
                "Ambiguous evidence identity"
            );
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
            access.recheck(&controls).await?;
            self.approved_for(
                tenant, user, context, profile,
                crate::application::ports::embedding_profiles::EmbeddingUse::Document,
            ).await?;
            let ranked: Ranking = serde_json::from_value(
                agent
                    .tenant_document_operation(
                        tenant,
                        DocumentOperation::Rank,
                        request,
                    )
                    .await?,
            )?;
            access.recheck(&controls).await?;
            self.approved_for(
                tenant,
                user,
                context,
                profile,
                crate::application::ports::embedding_profiles::EmbeddingUse::Document,
            )
            .await?;
            (engine, warnings) = ranked.apply(&mut items)?;
        } else {
            access.recheck(&controls).await?;
        }
        tracing::debug!(
            event.name = "evidence.query.completed",
            returned = items.len(),
            ranked = profile.is_some()
        );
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
                event_time_us: 1000,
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
