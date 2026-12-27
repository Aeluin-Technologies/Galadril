//! PostgreSQL implementation of cross-domain search.
//!
//! SECURITY:
//! - Always constrain by tenant_id in SQL.
//! - Callers must still apply SpiceDB/Loth filtering by entity_id.

use anyhow::{Context, Result, bail};
use serde_json::Value;
use sqlx::Row;

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::application::ports::search_store::{
    EmbeddingRow, EventRow, ObservationKind, SearchStore, StoredObservation,
};
use crate::domain::profiled_embedding::ProfiledEmbedding;

const HARD_LIMIT: i64 = 50;

/// Pin the signed index role and its space as one JSONB predicate.
fn index_identity(profile: &EmbeddingProfile) -> Value {
    let (field, digest) = match profile.index().artifact_sha256() {
        Some(artifact) => ("embedding_artifact_sha256", Some(artifact)),
        None => (
            "embedding_remote_identity_sha256",
            profile.index().remote_identity_sha256(),
        ),
    };
    serde_json::json!({
        "embedding_profile": profile.space_id(),
        "embedding_execution_id": profile.index().execution_id(),
        (field): digest,
        "model_name": profile.index().model(),
        "model_version": profile.index().revision()
    })
}

// The outer event selects the permission check. Reject a mismatched copy
// before it can stand in for the observation that the GOL writer admitted.
macro_rules! bound_observation {
    () => {
        " AND NULLIF(metadata->>'gol_receipt','') IS NOT NULL
          AND metadata#>>'{gol_value,tenant_id}'=tenant_id
          AND metadata#>>'{gol_value,entity_id}'=entity_id
          AND metadata#>>'{gol_value,modality}'=modality
          AND metadata#>>'{gol_value,event_id}'=NULLIF(metadata->>'event_id','') "
    };
}

const EMBEDDING_PAGE: &str = concat!(
    r#"
            WITH compatible AS MATERIALIZED (
                SELECT id, entity_id, modality, created_at, metadata, embedding
                FROM entity_embeddings
                WHERE tenant_id=$2 AND ($3::text IS NULL OR modality=$3)
                  AND embedding_profile=$4 AND modality=ANY($6::text[])
                  AND metadata->'gol_value' @> $5::jsonb
            "#,
    bound_observation!(),
    r#")
            SELECT id, entity_id, modality, created_at, metadata,
                   CASE WHEN $7 THEN embedding <=> $1::real[]::vector
                        ELSE embedding <-> $1::real[]::vector END AS score
            FROM compatible
            ORDER BY score ASC, id, created_at DESC LIMIT $8 OFFSET $9
            "#
);

pub struct PgSearchStore {
    database: Database,
}

impl PgSearchStore {
    /// Creates the PostgreSQL cross-domain search adapter.
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    /// Bounds SQL result counts to the public search contract.
    fn clamp_limit(limit: usize) -> i64 {
        i64::try_from(limit)
            .unwrap_or(i64::MAX)
            .clamp(1, HARD_LIMIT)
    }

    async fn fetch_evidence(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        after: Option<&crate::domain::evidence::EvidencePosition>,
        limit: usize,
        selected: Option<&[crate::domain::evidence::EvidencePosition]>,
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        let filter = filter.fields();
        let anchor = after.filter(|p| p.requires_anchor());
        let resume_time = after
            .map(|p| {
                sqlx::types::time::OffsetDateTime::from_unix_timestamp_nanos(
                    i128::from(p.micros) * 1000,
                )
            })
            .transpose()?;
        let keys = selected.unwrap_or_default();
        let stamps = keys
            .iter()
            .map(|key| {
                sqlx::types::time::OffsetDateTime::from_unix_timestamp_nanos(
                    i128::from(key.micros) * 1000,
                )
            })
            .collect::<Result<Vec<_>, _>>()?;
        let mut tx = self.database.tenant(tenant).await?;
        // Bound server work even if the request future is cancelled. Preserve
        // any tighter limit assigned by the operator to this database role.
        sqlx::query(
            "SELECT set_config('statement_timeout',
                least(coalesce(nullif(setting::bigint,0),15000),15000)::text,true)
             FROM pg_settings WHERE name='statement_timeout' AND unit='ms'"
        ).fetch_one(&mut *tx).await?;
        let rows=sqlx::query(r#"
            WITH candidates AS MATERIALIZED (
            SELECT COALESCE(p.source_id,e.properties->>'record_id',e.event_id) AS source_id,
                   e.event_id,e.event_time,COALESCE(p.unit_id,e.event_id) AS unit_id,
                   public_source.metadata,
                   COALESCE(p.text,'') AS text,COALESCE(p.facts,'[]'::jsonb) AS facts
            FROM eskg_events e
            LEFT JOIN LATERAL (
                SELECT source_id,unit_id,text,metadata,facts FROM pipeline_evidence pe
                WHERE pe.tenant_id=e.tenant_id AND pe.event_id=e.event_id AND pe.event_time=e.event_time
                ORDER BY unit_id,source_id
                LIMIT CASE WHEN $9::text IS NULL THEN 1 ELSE 128 END
            ) p ON TRUE
            CROSS JOIN LATERAL (
                SELECT COALESCE(p.metadata,e.properties->'source_metadata') AS descriptors
            ) raw
            CROSS JOIN LATERAL (
                SELECT COALESCE(jsonb_object_agg(key,value),'{}'::jsonb) AS metadata
                FROM jsonb_each(CASE WHEN jsonb_typeof(raw.descriptors)='object'
                    THEN raw.descriptors ELSE '{}'::jsonb END)
                WHERE CASE
                    WHEN key='participants' AND jsonb_typeof(value)='array'
                        THEN jsonb_array_length(value)<=100 AND NOT EXISTS (
                            SELECT 1 FROM jsonb_array_elements(value) AS member(item)
                            WHERE jsonb_typeof(item)<>'string' OR length(item#>>'{}')>320
                        )
                    WHEN key IN ('source_kind','name','filename','mime')
                        THEN jsonb_typeof(value)='string' AND octet_length(value#>>'{}')<=32768
                    ELSE key IN ('title','originator','correlation_id','occurred_at')
                         AND jsonb_typeof(value)='string' AND length(value#>>'{}')<=1024
                END
            ) public_source
            WHERE e.tenant_id=$1 AND e.event_time>=to_timestamp($2::double precision/1000)
              AND e.event_time<to_timestamp($3::double precision/1000)
              AND ($4::text IS NULL OR lower(public_source.metadata->>'originator')=$4)
              AND ($5::text IS NULL OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(public_source.metadata->'participants','[]'::jsonb)) address WHERE lower(address)=$5))
              AND ($6::text IS NULL OR public_source.metadata->>'correlation_id'=$6)
              AND ($7::text IS NULL OR EXISTS (SELECT 1 FROM jsonb_array_elements(
                    CASE WHEN jsonb_typeof(e.properties->'document_evidence')='array'
                         THEN e.properties->'document_evidence' ELSE '[]'::jsonb END
                  ) doc WHERE doc->>'source_id'=$7))
              AND ($8::text IS NULL OR e.properties->>'ontology_id'=$8)
              AND ($9::text IS NULL OR (p.unit_id IS NOT NULL AND (search_text_matches(p.text,$9) OR search_text_matches(public_source.metadata::text,$9))))
              AND ($11::text IS NULL OR
                  (e.event_time,e.event_id,COALESCE(p.unit_id,e.event_id),COALESCE(p.source_id,e.properties->>'record_id',e.event_id)) >=
                  ($13::timestamptz,$11,$12::text,$14::text))
              AND ($11::text IS NULL OR $15::boolean OR
                  (e.event_time,e.event_id,COALESCE(p.unit_id,e.event_id),COALESCE(p.source_id,e.properties->>'record_id',e.event_id)) <>
                  ($13::timestamptz,$11,$12::text,$14::text))
              AND ($16::text[] IS NULL OR
                  (e.event_id,e.event_time,COALESCE(p.unit_id,e.event_id),COALESCE(p.source_id,e.properties->>'record_id',e.event_id))
                  IN (SELECT * FROM unnest($16::text[], $17::timestamptz[], $18::text[], $19::text[])))
            ORDER BY e.event_time,e.event_id,COALESCE(p.unit_id,e.event_id),COALESCE(p.source_id,e.properties->>'record_id',e.event_id)
            LIMIT $10
            ), projection AS (
                SELECT *, ($16 IS NOT NULL OR ($15 AND (event_time,event_id,unit_id,source_id) =
                    ($13,$11,$12,$14))) AS disclose
                FROM candidates
            )
            SELECT event_id,event_time,unit_id,source_id,
                   CASE WHEN disclose THEN metadata ELSE '{}'::jsonb END AS metadata,
                   CASE WHEN disclose THEN text ELSE '' END AS text,
                   CASE WHEN disclose THEN facts ELSE '[]'::jsonb END AS facts
            FROM projection ORDER BY event_time,event_id,unit_id,source_id
        "#).bind(tenant).bind(filter.from_ms).bind(filter.until_ms).bind(&filter.originator).bind(&filter.participant).bind(&filter.correlation_id).bind(&filter.document_id).bind(&filter.ontology_id).bind(query).bind(Self::clamp_limit(limit) + i64::from(anchor.is_some()))
            .bind(after.map(|p| p.event.as_str()))
            .bind(after.map(|p| p.unit.as_str()))
            .bind(resume_time)
            .bind(after.map(|p| p.source.as_str()))
            .bind(anchor.is_some())
            .bind(selected.map(|rows| rows.iter().map(|key| key.event.as_str()).collect::<Vec<_>>()))
            .bind(stamps)
            .bind(keys.iter().map(|key| key.unit.as_str()).collect::<Vec<_>>())
            .bind(keys.iter().map(|key| key.source.as_str()).collect::<Vec<_>>())
            .fetch_all(&mut *tx).await.context("Evidence candidates unavailable")?;
        let mut results = Vec::with_capacity(rows.len());
        for row in rows {
            let metadata: Value = row.try_get("metadata")?;
            results.push(crate::domain::evidence::EvidenceRow {
                source_id: row.try_get("source_id")?,
                event_time_us: i64::try_from(
                    row.try_get::<sqlx::types::time::OffsetDateTime, _>(
                        "event_time",
                    )?
                    .unix_timestamp_nanos() /
                        1000,
                )?,
                event_id: row.try_get("event_id")?,
                event_time_ms: Self::to_ms(row.try_get("event_time")?),
                unit_id: row.try_get("unit_id")?,
                title: metadata
                    .get("title")
                    .or_else(|| metadata.get("name"))
                    .and_then(Value::as_str)
                    .unwrap_or("Document")
                    .into(),
                text: row.try_get("text")?,
                metadata,
                facts: serde_json::from_value(row.try_get("facts")?)?,
                score: 0.,
            });
        }
        if let Some(position) = anchor {
            let anchor =
                results.first().context("Evidence query unavailable")?;
            anyhow::ensure!(
                &crate::domain::evidence::EvidencePosition::try_from(anchor)? ==
                    position,
                "Evidence query unavailable"
            );
            let _anchor = results.remove(0);
        }
        tx.commit()
            .await
            .context("Evidence transaction unavailable")?;
        Ok(results)
    }

    /// Converts PostgreSQL timestamps to Unix milliseconds.
    fn to_ms(dt: sqlx::types::time::OffsetDateTime) -> i64 {
        dt.unix_timestamp() * 1000 + (dt.nanosecond() as i64 / 1_000_000)
    }
}

#[async_trait::async_trait]
impl SearchStore for PgSearchStore {
    async fn stored_run(
        &self,
        tenant: &str,
        pipeline: &str,
        step: &str,
        run: &str,
    ) -> Result<Vec<(String, Value)>> {
        let mut tx = self.database.tenant(tenant).await?;
        let rows = sqlx::query_as(
            "SELECT event_id, properties
             FROM eskg_events
             WHERE tenant_id=$1
               AND properties#>>'{gol_value,pipeline_id}'=$2
               AND properties#>>'{gol_value,step_id}'=$3
               AND octet_length(properties#>>'{gol_value,partition_report}') BETWEEN 1 AND 131072
               AND octet_length(properties->>'record_id')=64
               AND properties->>'record_id'=$4
             ORDER BY event_time DESC, event_id LIMIT 9"
        )
        .bind(tenant)
        .bind(pipeline)
        .bind(step)
        .bind(run)
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows)
    }

    async fn observations(
        &self,
        tenant: &str,
        kind: ObservationKind,
        ids: &[String],
        start_ms: i64,
        end_ms: i64,
    ) -> Result<Vec<StoredObservation>> {
        let statement = match kind {
            ObservationKind::Events => "SELECT event_id, NULL::text AS entity_id, NULL::text AS state_type,
                    jsonb_build_object('gol_symbol_key',properties->'gol_symbol_key',
                        'gol_receipt',properties->'gol_receipt','gol_value',properties->'gol_value') AS properties,
                    (extract(epoch from event_time)*1000000)::bigint AS time_us
                 FROM eskg_events WHERE tenant_id=$1 AND event_id=ANY($2::text[])
                 AND event_time>=to_timestamp($3::bigint/1000.0)
                 AND event_time<to_timestamp($4::bigint/1000.0)
                 ORDER BY event_time,event_id LIMIT 65",
            ObservationKind::History => "SELECT event_id,entity_id,state_type,
                    jsonb_build_object('gol_state_symbol_key',state_value->'gol_state_symbol_key',
                        'gol_state_id',state_value->'gol_state_id',
                        'gol_state_receipt',state_value->'gol_state_receipt',
                        'gol_state_value',state_value->'gol_state_value') AS properties,
                    (extract(epoch from event_time)*1000000)::bigint AS time_us
                 FROM entity_states WHERE tenant_id=$1 AND entity_id=ANY($2::text[])
                 AND event_time>=to_timestamp($3::bigint/1000.0)
                 AND event_time<to_timestamp($4::bigint/1000.0)
                 ORDER BY event_time,event_id,entity_id,state_type LIMIT 65",
        };
        let mut tx = self.database.tenant(tenant).await?;
        let rows = sqlx::query(statement)
            .bind(tenant)
            .bind(ids)
            .bind(start_ms)
            .bind(end_ms)
            .fetch_all(&mut *tx)
            .await?;
        tx.commit().await?;
        rows.into_iter()
            .map(|row| {
                Ok(StoredObservation {
                    event: row.try_get("event_id")?,
                    entity: row.try_get("entity_id")?,
                    state_type: row.try_get("state_type")?,
                    time_us: row.try_get("time_us")?,
                    properties: row.try_get("properties")?,
                })
            })
            .collect()
    }

    async fn partition_candidates(
        &self,
        tenant: &str,
        pipeline: &str,
        step: &str,
        limit: u8,
    ) -> Result<Vec<(String, Value)>> {
        let mut tx = self.database.tenant(tenant).await?;
        let rows = sqlx::query_as(
            "SELECT event_id, properties FROM eskg_events
             WHERE tenant_id=$1
               AND properties#>>'{gol_value,pipeline_id}'=$2
               AND properties#>>'{gol_value,step_id}'=$3
               AND octet_length(properties#>>'{gol_value,partition_report}') BETWEEN 1 AND 131072
               AND octet_length(properties#>>'{gol_value,pipeline_id}') BETWEEN 1 AND 128
               AND octet_length(properties#>>'{gol_value,step_id}') BETWEEN 1 AND 128
             ORDER BY event_time DESC, event_id LIMIT $4"
        )
        .bind(tenant)
        .bind(pipeline)
        .bind(step)
        .bind(i64::from(limit.min(32)))
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows)
    }

    async fn has_embeddings(
        &self,
        tenant: &str,
        modality: Option<&str>,
        profile: &EmbeddingProfile,
    ) -> Result<bool> {
        let mut tx = self.database.tenant(tenant).await?;
        let available = sqlx::query_scalar(concat!(
            "SELECT EXISTS(SELECT 1 FROM entity_embeddings WHERE tenant_id=$1
             AND embedding_profile=$3 AND ($2::text IS NULL OR modality=$2)
             AND modality=ANY($5::text[]) AND metadata->'gol_value' @> $4::jsonb",
             bound_observation!(), ")"
        ))
        .bind(tenant)
        .bind(modality)
        .bind(profile.space_id())
        .bind(index_identity(profile))
        .bind(profile.index().modalities())
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(available)
    }

    async fn evidence_keys(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        after: Option<&crate::domain::evidence::EvidencePosition>,
        limit: usize,
    ) -> Result<Vec<crate::domain::evidence::EvidencePosition>> {
        let probes = self
            .fetch_evidence(tenant, filter, query, after, limit, None)
            .await?;
        Ok(probes
            .iter()
            .map(crate::domain::evidence::EvidencePosition::scan_past)
            .collect())
    }

    async fn evidence_rows(
        &self,
        tenant: &str,
        filter: &crate::domain::evidence::ValidatedEvidenceFilter,
        query: Option<&str>,
        selected: &[crate::domain::evidence::EvidencePosition],
    ) -> Result<Vec<crate::domain::evidence::EvidenceRow>> {
        if selected.is_empty() {
            return Ok(Vec::new());
        }
        anyhow::ensure!(selected.len() <= 50, "Invalid evidence selection");
        self.fetch_evidence(
            tenant,
            filter,
            query,
            None,
            selected.len(),
            Some(selected),
        )
        .await
    }

    /// Searches tenant events with parameterized structured constraints.
    async fn search_events(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
    ) -> Result<Vec<EventRow>> {
        self.search_events_page(tenant_id, event_type, text, limit, 0)
            .await
    }

    async fn search_events_page(
        &self,
        tenant_id: &str,
        event_type: Option<&str>,
        text: Option<&str>,
        limit: usize,
        offset: u32,
    ) -> Result<Vec<EventRow>> {
        let lim = Self::clamp_limit(limit);

        let mut tx = self.database.tenant(tenant_id).await?;
        let rows = if let Some(et) = event_type {
            if let Some(t) = text {
                sqlx::query(
                    r#"
                    SELECT event_id, event_type, event_time, properties
                    FROM eskg_events
                    WHERE tenant_id = $1
                      AND event_type = $2
                      AND search_text_matches(properties::text, $3)
                    ORDER BY event_time DESC, event_id, event_type
                    LIMIT $4 OFFSET $5
                    "#,
                )
                .bind(tenant_id)
                .bind(et)
                .bind(t)
                .bind(lim)
                .bind(i64::from(offset))
                .fetch_all(&mut *tx)
                .await
                .context("Failed to search eskg_events by type+text")?
            } else {
                sqlx::query(
                    r#"
                    SELECT event_id, event_type, event_time, properties
                    FROM eskg_events
                    WHERE tenant_id = $1
                      AND event_type = $2
                    ORDER BY event_time DESC, event_id, event_type
                    LIMIT $3 OFFSET $4
                    "#,
                )
                .bind(tenant_id)
                .bind(et)
                .bind(lim)
                .bind(i64::from(offset))
                .fetch_all(&mut *tx)
                .await
                .context("Failed to search eskg_events by type")?
            }
        } else if let Some(t) = text {
            sqlx::query(
                r#"
                SELECT event_id, event_type, event_time, properties
                FROM eskg_events
                WHERE tenant_id = $1
                  AND search_text_matches(properties::text, $2)
                ORDER BY event_time DESC, event_id, event_type
                LIMIT $3 OFFSET $4
                "#,
            )
            .bind(tenant_id)
            .bind(t)
            .bind(lim)
            .bind(i64::from(offset))
            .fetch_all(&mut *tx)
            .await
            .context("Failed to search eskg_events by text")?
        } else {
            bail!("search_events requires event_type or text");
        };

        tx.commit()
            .await
            .context("Failed to commit event search tx")?;

        let mut out = Vec::with_capacity(rows.len());
        for row in rows {
            let event_id: String = row.try_get("event_id")?;
            let event_type: String = row.try_get("event_type")?;
            let event_time: sqlx::types::time::OffsetDateTime =
                row.try_get("event_time")?;
            let properties: Value = row.try_get("properties")?;

            out.push(EventRow {
                event_id,
                event_type,
                event_time_ms: Self::to_ms(event_time),
                properties,
            });
        }

        Ok(out)
    }

    /// Executes a bounded tenant nearest-neighbor search through RLS.
    async fn search_embeddings_top_k(
        &self,
        tenant_id: &str,
        modality: Option<&str>,
        embedding: &ProfiledEmbedding,
        k: usize,
    ) -> Result<Vec<EmbeddingRow>> {
        self.search_embeddings_page(tenant_id, modality, embedding, k, 0)
            .await
    }

    async fn search_embeddings_page(
        &self,
        tenant_id: &str,
        modality: Option<&str>,
        embedding: &ProfiledEmbedding,
        k: usize,
        offset: u32,
    ) -> Result<Vec<EmbeddingRow>> {
        let lim = Self::clamp_limit(k);
        let mut tx = self.database.tenant(tenant_id).await?;

        // Materialize the compatible slice before distance evaluation.
        // Approximate indexes spanning several spaces must never
        // nominate candidates here.
        let profile = embedding.contract();
        let rows = sqlx::query(EMBEDDING_PAGE)
            .bind(embedding.as_slice())
            .bind(tenant_id)
            .bind(modality)
            .bind(profile.space_id())
            .bind(index_identity(profile))
            .bind(profile.index().modalities())
            .bind(profile.metric() == "cosine")
            .bind(lim)
            .bind(i64::from(offset))
            .fetch_all(&mut *tx)
            .await
            .context("Entity search unavailable")?;

        tx.commit()
            .await
            .context("Failed to commit embedding search tx")?;

        let mut out = Vec::with_capacity(rows.len());
        for row in rows {
            let id: Option<String> = row.try_get("id")?;
            let entity_id: String = row.try_get("entity_id")?;
            let modality: String = row.try_get("modality")?;
            let created_at: sqlx::types::time::OffsetDateTime =
                row.try_get("created_at")?;
            let metadata: Value = row.try_get("metadata")?;
            let score: f64 = row.try_get("score")?;

            anyhow::ensure!(
                score.abs() <= f64::from(f32::MAX),
                "Invalid distance"
            );
            #[expect(
                clippy::cast_possible_truncation,
                reason = "EmbeddingRow stores a binary32 score after checking the finite range"
            )]
            let score = score as f32;
            out.push(EmbeddingRow {
                profile_id: embedding.profile().to_owned(),
                id,
                entity_id,
                modality,
                created_at_ms: Self::to_ms(created_at),
                metadata,
                score,
            });
        }

        Ok(out)
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/search/event_storage.rs"]
mod event_storage;
#[cfg(test)]
#[path = "../../../../tests/support/search/evidence_access.rs"]
mod evidence_access;
#[cfg(test)]
#[path = "../../../../tests/support/search/vector_storage.rs"]
mod vector_storage;
