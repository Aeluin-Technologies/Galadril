//! Document projections publish atomically and join live source state before
//! retrieval.

use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};
use sqlx::postgres::PgArguments;
use sqlx::query::QueryScalar;
use sqlx::types::Json;
use sqlx::{AssertSqlSafe, Postgres};

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::document_index::{
    Candidates, DocumentIndex, FactHit, GraphLink, IndexJob, IndexScope,
};
use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::domain::document_retrieval::{
    Feature, IndexStage, SearchHit, SearchMode, Unit, validate_index,
};
use crate::domain::pengolo::Record as SourceRecord;

pub struct PgDocumentIndex {
    database: Database,
}

fn now() -> i64 {
    chrono::Utc::now().timestamp_millis()
}

impl PgDocumentIndex {
    pub fn new(database: Database) -> Self {
        Self { database }
    }
}

const SCOPE: &str = "FROM retrieval_units u JOIN pengolo_records r ON r.tenant_id=u.tenant_id AND r.kind='file' AND r.id=u.source_id WHERE u.tenant_id=$1 AND $9::text IS NOT NULL AND r.data->>'uploadPolicy'=$10 AND r.data->>'status'='ready' AND r.expires_at>$8 AND u.source_checksum=r.data->>'checksum' AND u.revision=r.data#>>'{retrieval,revision}' AND (($3::text IS NULL AND r.project_id IS NULL AND r.owner_id=$2) OR ($3::text IS NOT NULL AND r.project_id=$3)) AND (cardinality($4::text[])=0 OR r.id=ANY($4)) AND (cardinality($5::text[])=0 OR r.data->>'mime'=ANY($5)) AND ($6::bigint IS NULL OR r.updated_at >= $6) AND ($7::bigint IS NULL OR r.updated_at <= $7)";
const HIT: &str = "'file',jsonb_build_object('id',r.id,'ownerId',r.owner_id,'projectId',r.project_id,'expiresAt',r.expires_at,'revision',r.revision,'updatedAt',r.updated_at,'data',r.data-'key'-'stagingKey'-'uploadPolicy'-'uploadContext'),'sourceId',u.source_id,'sourceChecksum',u.source_checksum,'unitId',u.id,'filename',r.data->>'name','mime',r.data->>'mime','text',u.text,'page',(u.location->>'page')::integer,'start',(u.location->>'start')::bigint,'end',(u.location->>'end')::bigint,'relevance',NULL,'graphScore',NULL,'facts',u.facts";

fn scoped<'a>(
    sql: &'a str,
    scope: IndexScope<'a>,
) -> QueryScalar<'a, Postgres, Value, PgArguments> {
    let parameters = scope.input.parameters();
    sqlx::query_scalar(AssertSqlSafe(sql))
        .bind(scope.tenant)
        .bind(scope.owner)
        .bind(parameters.project_id.as_deref())
        .bind(&parameters.file_ids)
        .bind(&parameters.mime_types)
        .bind(parameters.updated_after)
        .bind(parameters.updated_before)
        .bind(now())
        .bind(&parameters.query)
        .bind(scope.upload_pin)
}

/// Keep the queue claim and the source principal, project and privacy stamp
/// stable through any change to live evidence.
async fn lock_source(
    tx: &mut sqlx::Transaction<'_, Postgres>,
    tenant: &str,
    job: &IndexJob,
) -> Result<()> {
    let live: Option<String> = sqlx::query_scalar(
      r#"SELECT r.id FROM pengolo_records r
         JOIN retrieval_jobs j ON j.tenant_id=r.tenant_id AND j.source_id=r.id
         WHERE r.tenant_id=$1 AND r.kind='file' AND r.id=$2
           AND r.data->>'checksum'=$3 AND r.data->>'status'='ready' AND r.expires_at>$4
           AND j.lease=$5 AND j.lease_expires>$4 AND r.owner_id=$6
           AND r.project_id IS NOT DISTINCT FROM $7
           AND r.data->>'uploadPolicy' IS NOT DISTINCT FROM $9
           AND ($8 IS TRUE OR COALESCE(r.data->>'privateContext','false')='false')
         FOR UPDATE OF r,j"#)
      .bind(tenant).bind(&job.source_id).bind(&job.checksum).bind(now()).bind(&job.lease)
      .bind(&job.file.owner_id).bind(&job.file.project_id)
      .bind(job.file.data.get("privateContext").and_then(Value::as_bool))
      .bind(job.file.data.get("uploadPolicy").and_then(Value::as_str))
      .fetch_optional(&mut **tx).await?;
    ensure!(live.is_some(), "Stale document indexing result");
    Ok(())
}

async fn activate_revision(
    tx: &mut sqlx::Transaction<'_, Postgres>,
    tenant: &str,
    job: &IndexJob,
    profile: Option<&str>,
    warnings: &[String],
) -> Result<()> {
    lock_source(tx, tenant, job).await?;
    sqlx::query("UPDATE pengolo_records SET data=jsonb_set(data,'{retrieval}',$3),revision=revision+1 WHERE tenant_id=$1 AND kind='file' AND id=$2")
            .bind(tenant).bind(&job.source_id).bind(json!({"revision":job.revision,"profileId":profile,"status":"ready","warnings":warnings})).execute(&mut **tx).await?;
    sqlx::query("DELETE FROM retrieval_units WHERE tenant_id=$1 AND source_id=$2 AND revision<>$3")
        .bind(tenant)
        .bind(&job.source_id)
        .bind(&job.revision)
        .execute(&mut **tx)
        .await?;
    Ok(())
}

#[async_trait::async_trait]
impl DocumentIndex for PgDocumentIndex {
    #[tracing::instrument(skip_all)]
    async fn progress(
        &self,
        tenant: &str,
        job: &IndexJob,
        stage: IndexStage,
        percent: u8,
    ) -> Result<()> {
        ensure!(percent < 100, "Index progress exceeds limit");
        let mut tx = self.database.tenant(tenant).await?;
        let result = sqlx::query("UPDATE retrieval_jobs j SET progress=$4::jsonb || jsonb_build_object('percent',GREATEST(COALESCE((j.progress->>'percent')::integer,0),$6)) FROM pengolo_records r WHERE j.tenant_id=$1 AND j.source_id=$2 AND j.lease=$3 AND j.lease_expires>$5 AND r.tenant_id=j.tenant_id AND r.kind='file' AND r.id=j.source_id AND r.data->>'checksum'=j.source_checksum AND r.expires_at>$5 AND r.data->>'status'='ready'")
            .bind(tenant).bind(&job.source_id).bind(&job.lease).bind(json!({"stage":stage,"percent":percent})).bind(now()).bind(i32::from(percent)).execute(&mut *tx).await?;
        ensure!(result.rows_affected() == 1, "Index progress lease lost");
        tx.commit().await?;
        tracing::debug!(event.name = "document.index.progress", stage = ?stage, percent);
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn graph_expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[GraphLink],
    ) -> Result<Vec<SearchHit>> {
        ensure!(seeds.len() <= 1024, "Graph seed budget exceeded");
        if seeds.is_empty() {
            return Ok(Vec::new());
        }
        let mut tx = self.database.tenant(scope.tenant).await?;
        let scope_sql = SCOPE.replacen("FROM retrieval_units u", "FROM retrieval_units u JOIN eskg_events e ON e.tenant_id=u.tenant_id AND e.properties->'document_evidence' @> jsonb_build_array(jsonb_build_object('source_id',u.source_id,'checksum',encode(decode(u.source_checksum,'base64'),'hex'))) JOIN entity_states s ON s.tenant_id=e.tenant_id AND s.event_id=e.event_id AND s.event_time=e.event_time",1);
        let sql = format!(
            "SELECT DISTINCT jsonb_build_object({HIT},'similarity',NULL,'rankScore',0.) {scope_sql} AND EXISTS(SELECT 1 FROM jsonb_to_recordset($11) seed(entity_id text,event_id text) WHERE seed.entity_id=s.entity_id OR seed.event_id=s.event_id) ORDER BY 1 LIMIT 257"
        );
        let rows = scoped(&sql, scope)
            .bind(serde_json::to_value(seeds)?)
            .fetch_all(&mut *tx)
            .await?;
        ensure!(rows.len() <= 256, "Graph expansion budget exceeded");
        tx.commit().await?;
        rows.into_iter()
            .map(|row| Ok(serde_json::from_value(row)?))
            .collect()
    }

    #[tracing::instrument(skip_all)]
    async fn graph_links(
        &self,
        scope: IndexScope<'_>,
        units: &[String],
    ) -> Result<Vec<GraphLink>> {
        ensure!(units.len() <= 256, "Graph evidence exceeds scope");
        if units.is_empty() {
            return Ok(Vec::new());
        }
        let mut tx = self.database.tenant(scope.tenant).await?;
        let scope_sql = SCOPE.replacen("FROM retrieval_units u", "FROM retrieval_units u JOIN eskg_events e ON e.tenant_id=u.tenant_id AND e.properties->'document_evidence' @> jsonb_build_array(jsonb_build_object('source_id',u.source_id,'checksum',encode(decode(u.source_checksum,'base64'),'hex'))) JOIN entity_states s ON s.tenant_id=e.tenant_id AND s.event_id=e.event_id AND s.event_time=e.event_time",1);
        let sql = format!(
            "SELECT DISTINCT jsonb_build_object('passage_id',u.id,'entity_id',s.entity_id,'event_id',s.event_id,'state_type',s.state_type) {scope_sql} AND u.id=ANY($11::text[]) ORDER BY 1 LIMIT 1025"
        );
        let rows = scoped(&sql, scope).bind(units).fetch_all(&mut *tx).await?;
        ensure!(rows.len() <= 1024, "Graph link budget exceeded");
        tx.commit().await?;
        rows.into_iter()
            .map(|row| Ok(serde_json::from_value(row)?))
            .collect()
    }

    #[tracing::instrument(skip_all)]
    async fn enqueue(&self, tenant: &str, source: &str) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let result = sqlx::query(
            r#"
            INSERT INTO retrieval_jobs(tenant_id,source_id,source_checksum)
            SELECT tenant_id,id,data->>'checksum' FROM pengolo_records
            WHERE tenant_id=$1 AND kind='file' AND id=$2
              AND data->>'status'='ready' AND expires_at>$3
            ON CONFLICT(tenant_id,source_id) DO UPDATE SET
                progress=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN EXCLUDED.progress ELSE retrieval_jobs.progress END,
                work_revision=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN NULL ELSE retrieval_jobs.work_revision END,
                source_checksum=EXCLUDED.source_checksum,
                attempts=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN 0 ELSE retrieval_jobs.attempts END,
                next_attempt=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN 0 ELSE retrieval_jobs.next_attempt END,
                lease=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN NULL ELSE retrieval_jobs.lease END,
                lease_expires=CASE WHEN retrieval_jobs.source_checksum<>EXCLUDED.source_checksum
                    OR (retrieval_jobs.attempts=8 AND retrieval_jobs.lease_expires<=$3)
                    THEN 0 ELSE retrieval_jobs.lease_expires END
        "#,
        )
        .bind(tenant)
        .bind(source)
        .bind(now())
        .execute(&mut *tx)
        .await?;
        ensure!(
            result.rows_affected() == 1,
            "Document unavailable for indexing"
        );
        tx.commit().await?;
        Ok(())
    }

    async fn tenants_with_work(&self) -> Result<Vec<String>> {
        self.database.document_index_tenants().await
    }

    async fn renew(&self, tenant: &str, job: &IndexJob) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let renewed = sqlx::query(
            r#"UPDATE retrieval_jobs j SET lease_expires=$4+300000
               FROM pengolo_records r
               WHERE j.tenant_id=$1 AND j.source_id=$2 AND j.lease=$3 AND j.lease_expires>$4
                 AND r.tenant_id=j.tenant_id AND r.kind='file' AND r.id=j.source_id
                 AND r.data->>'checksum'=j.source_checksum AND r.expires_at>$4
                 AND r.data->>'status'='ready' AND r.owner_id=$5
                 AND r.project_id IS NOT DISTINCT FROM $6
                 AND r.data->>'uploadPolicy' IS NOT DISTINCT FROM $8
                 AND j.source_checksum=$9
                 AND ($7 IS TRUE OR COALESCE(r.data->>'privateContext','false')='false')"#,
        )
        .bind(tenant)
        .bind(&job.source_id)
        .bind(&job.lease)
        .bind(now())
        .bind(&job.file.owner_id)
        .bind(&job.file.project_id)
        .bind(job.file.data.get("privateContext").and_then(Value::as_bool))
        .bind(job.file.data.get("uploadPolicy").and_then(Value::as_str))
        .bind(&job.checksum)
        .execute(&mut *tx)
        .await?;
        ensure!(renewed.rows_affected() == 1, "Document indexing lease lost");
        tx.commit().await?;
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn claim(&self, tenant: &str) -> Result<Option<IndexJob>> {
        let mut tx = self.database.tenant(tenant).await?;
        let value: Option<(String, String, Option<String>, Json<SourceRecord>, bool)> = sqlx::query_as(
            r#"SELECT j.source_id,j.source_checksum,j.work_revision,
                      jsonb_build_object('id',r.id,'ownerId',r.owner_id,'projectId',r.project_id,
                        'expiresAt',r.expires_at,'revision',r.revision,'updatedAt',r.updated_at,'data',r.data),
                      (NOT (r.data ? 'privateContext') AND
                       COALESCE(p.data->>'executionContext',p.data->>'litigationBranch') IS NOT NULL)
               FROM retrieval_jobs j
               JOIN pengolo_records r ON r.tenant_id=j.tenant_id AND r.kind='file' AND r.id=j.source_id
               LEFT JOIN pengolo_records p ON p.tenant_id=r.tenant_id AND p.kind='project' AND p.id=r.project_id
               WHERE j.tenant_id=$1 AND j.attempts<8 AND j.next_attempt<=$2 AND j.lease_expires<=$2
                 AND r.expires_at>$2 AND r.data->>'status'='ready' AND r.data->>'checksum'=j.source_checksum
               ORDER BY j.next_attempt,j.source_id FOR UPDATE OF j SKIP LOCKED LIMIT 1"#,
        )
        .bind(tenant)
        .bind(now())
        .fetch_optional(&mut *tx)
        .await?;
        let Some((
            source_id,
            checksum,
            revision,
            Json(mut file),
            legacy_private,
        )) = value
        else {
            tx.commit().await?;
            return Ok(None);
        };
        let lease = uuid::Uuid::new_v4().simple().to_string();
        // Older project files have no privacy stamp and cannot reuse a raw
        // index.
        let revision = revision
            .filter(|_| !legacy_private)
            .unwrap_or_else(|| uuid::Uuid::new_v4().simple().to_string());
        sqlx::query("UPDATE retrieval_jobs SET lease=$3,lease_expires=$4,attempts=attempts+1,work_revision=$5 WHERE tenant_id=$1 AND source_id=$2").bind(tenant).bind(&source_id).bind(&lease).bind(now()+300000).bind(&revision).execute(&mut *tx).await?;
        sqlx::query("DELETE FROM retrieval_units u USING pengolo_records r WHERE u.tenant_id=$1 AND u.source_id=$2 AND r.tenant_id=u.tenant_id AND r.kind='file' AND r.id=u.source_id AND u.revision<>$3 AND u.revision IS DISTINCT FROM r.data#>>'{retrieval,revision}'").bind(tenant).bind(&source_id).bind(&revision).execute(&mut *tx).await?;
        let completed: Vec<String> = sqlx::query_scalar("SELECT id FROM retrieval_units u WHERE tenant_id=$1 AND source_id=$2 AND revision=$3 AND enriched AND EXISTS (SELECT 1 FROM retrieval_features f WHERE f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision AND f.ordinal=-1 AND f.index_execution_id IS NOT NULL)")
            .bind(tenant).bind(&source_id).bind(&revision).fetch_all(&mut *tx).await?;
        let profiles: Vec<String> = sqlx::query_scalar("SELECT DISTINCT f.profile_id FROM retrieval_features f JOIN retrieval_units u ON u.tenant_id=f.tenant_id AND u.id=f.unit_id AND u.revision=f.revision WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3 AND u.enriched AND f.ordinal=-1 AND f.index_execution_id IS NOT NULL ORDER BY f.profile_id")
            .bind(tenant).bind(&source_id).bind(&revision).fetch_all(&mut *tx).await?;

        if legacy_private {
            file.data
                .as_object_mut()
                .context("Invalid source metadata")?
                .insert("privateContext".into(), json!(true));
        }
        let units = if file
            .data
            .pointer("/retrieval/revision")
            .and_then(Value::as_str) ==
            Some(revision.as_str())
        {
            let values: Vec<Json<Unit>> = sqlx::query_scalar("SELECT jsonb_build_object('id',id,'ordinal',ordinal,'text',text,'start',location->'start','end',location->'end','page',location->'page','facts',facts) FROM retrieval_units WHERE tenant_id=$1 AND source_id=$2 AND revision=$3 ORDER BY ordinal LIMIT 2049")
                .bind(tenant).bind(&source_id).bind(&revision).fetch_all(&mut *tx).await?;
            ensure!(
                values.len() <= 2048,
                "Resumed document exceeds chunk budget"
            );
            Some(values.into_iter().map(|Json(unit)| unit).collect())
        } else {
            None
        };
        tx.commit().await?;
        tracing::info!(
            event.name = "document.index.claimed",
            completed = completed.len()
        );
        Ok(Some(IndexJob {
            source_id,
            checksum,
            lease,
            revision,
            completed: completed.into_iter().collect(),
            profiles,
            units,
            file,
        }))
    }

    #[tracing::instrument(skip_all)]
    async fn stage(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        features: &[Feature],
        profile: Option<&EmbeddingProfile>,
    ) -> Result<()> {
        validate_index(&job.source_id, units, features)?;
        ensure!(
            features.is_empty() ||
                profile.is_some_and(|p| p.metric() == "cosine" &&
                    features
                        .iter()
                        .all(
                            |feature| feature.embedding.len() == p.dimension()
                        )),
            "Invalid indexing profile"
        );

        // SQLx encodes bind arguments eagerly. Prepare the borrowed slices
        // before taking either the job or its source row lock.
        let identifiers: Vec<&str> =
            units.iter().map(|unit| unit.id.as_str()).collect();
        let write_units = sqlx::query("INSERT INTO retrieval_units(tenant_id,source_id,source_checksum,revision,id,ordinal,text,location,facts) SELECT $1,$2,$3,$4,x.id,x.ordinal,x.text,jsonb_build_object('start',x.start,'end',x.\"end\",'page',x.page),x.facts FROM jsonb_to_recordset($5) AS x(id text,ordinal integer,text text,start bigint,\"end\" bigint,page integer,facts jsonb) ON CONFLICT(tenant_id,id,revision) DO UPDATE SET facts=EXCLUDED.facts,enriched=false")
            .bind(tenant).bind(&job.source_id).bind(&job.checksum).bind(&job.revision).bind(Json(units));
        let write_features = (!features.is_empty()).then(|| {
            sqlx::query("INSERT INTO retrieval_features(tenant_id,unit_id,revision,ordinal,profile_id,embedding,index_execution_id) SELECT $1,x.unit_id,$2,x.ordinal,$3,x.embedding,$5 FROM jsonb_to_recordset($4) AS x(unit_id text,ordinal integer,embedding real[]) ON CONFLICT(tenant_id,unit_id,revision,ordinal,profile_id) DO UPDATE SET embedding=EXCLUDED.embedding,index_execution_id=EXCLUDED.index_execution_id")
                .bind(tenant).bind(&job.revision).bind(profile.map(EmbeddingProfile::space_id)).bind(Json(features)).bind(profile.map(|p|p.index().execution_id()))
        });

        // Replacing a fact invalidates its vectors in every space, even at the
        // same ordinal.
        let invalidate = sqlx::query(
            r#"DELETE FROM retrieval_features f
               USING retrieval_units u, jsonb_to_recordset($4) AS x(id text,facts jsonb)
               WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3 AND u.id=x.id
                 AND f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision
                 AND f.ordinal>=0 AND (u.facts->f.ordinal) IS DISTINCT FROM (x.facts->f.ordinal)"#)
        .bind(tenant).bind(&job.source_id).bind(&job.revision).bind(Json(units));

        let mut tx = self.database.tenant(tenant).await?;
        lock_source(&mut tx, tenant, job).await?;
        invalidate.execute(&mut *tx).await?;
        write_units.execute(&mut *tx).await?;
        sqlx::query("UPDATE retrieval_units SET phrases=ARRAY(SELECT DISTINCT lower(phrase.value) FROM jsonb_array_elements(facts) fact CROSS JOIN LATERAL (VALUES(fact->>'subject'),(fact->>'object')) phrase(value)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3 AND id=ANY($4::text[])").bind(tenant).bind(&job.source_id).bind(&job.revision).bind(&identifiers).execute(&mut *tx).await?;
        if let Some(write_features) = write_features {
            write_features.execute(&mut *tx).await?;
        }
        tx.commit().await?;
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn complete(
        &self,
        tenant: &str,
        job: &IndexJob,
        units: &[Unit],
        profiles: &[EmbeddingProfile],
    ) -> Result<()> {
        ensure!(!profiles.is_empty(), "No complete embedding profiles");
        let spaces: Vec<_> =
            profiles.iter().map(EmbeddingProfile::space_id).collect();
        let encoders: Vec<_> =
            profiles.iter().map(|p| p.index().execution_id()).collect();
        let identifiers: Vec<&str> =
            units.iter().map(|unit| unit.id.as_str()).collect();
        let mut tx = self.database.tenant(tenant).await?;
        let active: Option<String> = sqlx::query_scalar("SELECT source_id FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2 AND lease=$3 AND lease_expires>$4 FOR UPDATE")
            .bind(tenant).bind(&job.source_id).bind(&job.lease).bind(now()).fetch_optional(&mut *tx).await?;
        ensure!(active.is_some(), "Index completion lease lost");
        let result = sqlx::query(
          r#"UPDATE retrieval_units u SET enriched=true
             WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3 AND u.id=ANY($4)
               AND NOT EXISTS (
                 SELECT 1 FROM unnest($5::text[],$6::text[]) AS p(space_id,execution_id)
                 WHERE (SELECT count(*) FROM retrieval_features f
                        WHERE f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision
                          AND f.profile_id=p.space_id AND f.index_execution_id=p.execution_id)
                       <>1+jsonb_array_length(u.facts)
               )"#)
            .bind(tenant).bind(&job.source_id).bind(&job.revision).bind(&identifiers).bind(&spaces).bind(&encoders).execute(&mut *tx).await?;
        ensure!(
            result.rows_affected() == u64::try_from(units.len())?,
            "Incomplete indexing features"
        );
        sqlx::query(
            "UPDATE retrieval_jobs SET attempts=0 WHERE tenant_id=$1 AND source_id=$2 AND lease=$3",
        )
        .bind(tenant)
        .bind(&job.source_id)
        .bind(&job.lease)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn checkpoint(
        &self,
        tenant: &str,
        job: &IndexJob,
        warnings: &[String],
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        activate_revision(&mut tx, tenant, job, None, warnings).await?;
        tx.commit().await?;
        tracing::info!(event.name = "document.index.text_available");
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn publish(
        &self,
        tenant: &str,
        job: &IndexJob,
        profile: Option<&str>,
        warnings: &[String],
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        activate_revision(&mut tx, tenant, job, profile, warnings).await?;
        let transient = warnings.iter().any(|warning| {
            matches!(
                warning.as_str(),
                "embeddings_unavailable" |
                    "extraction_unavailable" |
                    "graph_extraction_unavailable"
            )
        });
        let unauthorized = warnings
            .iter()
            .any(|warning| warning == "graph_extraction_unauthorized");
        if unauthorized {
            sqlx::query("UPDATE retrieval_jobs SET attempts=8,lease=NULL,lease_expires=0 WHERE tenant_id=$1 AND source_id=$2 AND lease=$3")
                .bind(tenant).bind(&job.source_id).bind(&job.lease).execute(&mut *tx).await?;
        } else if transient {
            sqlx::query("UPDATE retrieval_jobs SET lease=NULL,lease_expires=0,next_attempt=$4+least(3600000,(1000*power(2,attempts))::bigint) WHERE tenant_id=$1 AND source_id=$2 AND lease=$3").bind(tenant).bind(&job.source_id).bind(&job.lease).bind(now()).execute(&mut *tx).await?;
        } else {
            sqlx::query(
                "DELETE FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2 AND lease=$3",
            )
            .bind(tenant)
            .bind(&job.source_id)
            .bind(&job.lease)
            .execute(&mut *tx)
            .await?;
        }
        tx.commit().await?;
        if unauthorized {
            tracing::warn!(event.name = "document.index.credentials_refused");
        }
        tracing::info!(event.name = "document.index.published", unauthorized);
        Ok(())
    }

    async fn fail(
        &self,
        tenant: &str,
        job: &IndexJob,
        code: &str,
    ) -> Result<()> {
        ensure!(
            matches!(
                code,
                "unsupported" | "unavailable" | "invalid" | "profile_changed"
            ),
            "Invalid indexing failure"
        );
        let mut tx = self.database.tenant(tenant).await?;
        // An expired attempt cannot change the retry schedule or publish a
        // terminal failure, even while its old lease token is still stored.
        let attempts: Option<i32> = sqlx::query_scalar(
            "UPDATE retrieval_jobs
             SET lease=NULL,lease_expires=0,
                 work_revision=CASE WHEN $5 THEN NULL ELSE work_revision END,
                 next_attempt=$4+least(3600000,(1000*power(2,attempts))::bigint)
             WHERE tenant_id=$1 AND source_id=$2 AND lease=$3 AND lease_expires>$4
             RETURNING attempts",
        )
        .bind(tenant)
        .bind(&job.source_id)
        .bind(&job.lease)
        .bind(now())
        .bind(code == "profile_changed")
        .fetch_optional(&mut *tx)
        .await?;
        if attempts == Some(8) {
            sqlx::query(
                "UPDATE pengolo_records
                 SET data=jsonb_set(data,'{retrieval}',jsonb_build_object(
                     'status','failed','warnings',jsonb_build_array($3::text))),
                     revision=revision+1
                 WHERE tenant_id=$1 AND kind='file' AND id=$2
                   AND data->>'checksum'=$4
                   AND data#>>'{retrieval,status}' IS DISTINCT FROM 'ready'",
            )
            .bind(tenant)
            .bind(&job.source_id)
            .bind(code)
            .bind(&job.checksum)
            .execute(&mut *tx)
            .await?;
        }
        tx.commit().await?;

        if attempts.is_some() {
            tracing::warn!(
                event.name = "document.index.deferred",
                failure = code
            );
        }
        Ok(())
    }

    #[tracing::instrument(skip_all)]
    async fn expand(
        &self,
        scope: IndexScope<'_>,
        seeds: &[FactHit],
    ) -> Result<Vec<SearchHit>> {
        ensure!(seeds.len() <= 5, "Graph seed budget exceeded");
        let mut weights = std::collections::HashMap::<String, f64>::new();
        for seed in seeds {
            ensure!(
                seed.similarity.is_finite() &&
                    (0.0..=1.0).contains(&seed.similarity),
                "Invalid graph seed"
            );
            for phrase in [&seed.fact.subject, &seed.fact.object] {
                weights
                    .entry(phrase.to_lowercase())
                    .and_modify(|weight| *weight = weight.max(seed.similarity))
                    .or_insert(seed.similarity);
            }
        }
        let mut tx = self.database.tenant(scope.tenant).await?;
        let mut visited = Vec::<String>::new();
        let mut result = Vec::new();
        let seed_ids: Vec<&str> =
            seeds.iter().map(|seed| seed.passage_id.as_str()).collect();
        for _depth in 0..4 {
            if weights.is_empty() || result.len() >= 128 {
                break;
            }
            let keys: Vec<&str> = weights.keys().map(String::as_str).collect();
            let score = "(SELECT sum(weight.value::float8)/sqrt(greatest(cardinality(u.phrases),1)) FROM jsonb_each_text($12::jsonb) weight WHERE weight.key=ANY(u.phrases))";
            let sql = format!(
                "SELECT jsonb_build_object({HIT},'similarity',NULL,'rankScore',COALESCE({score},0.)) {SCOPE} AND (u.phrases && $11::text[] OR u.id=ANY($13::text[])) AND NOT (u.id=ANY($14::text[])) ORDER BY (u.id=ANY($13::text[])) DESC,COALESCE({score},0.) DESC,u.id,u.revision LIMIT $15"
            );
            let rows = scoped(&sql, scope)
                .bind(&keys)
                .bind(serde_json::to_value(&weights)?)
                .bind(&seed_ids)
                .bind(&visited)
                .bind(i64::try_from((128 - result.len()).min(32))?)
                .fetch_all(&mut *tx)
                .await?;
            let mut next = std::collections::HashMap::<String, f64>::new();
            for value in rows {
                let hit: SearchHit = serde_json::from_value(value)?;
                for fact in &hit.facts {
                    for phrase in [&fact.subject, &fact.object] {
                        next.entry(phrase.to_lowercase())
                            .and_modify(|weight| {
                                *weight = weight.max(hit.rank_score * 0.5)
                            })
                            .or_insert(hit.rank_score * 0.5);
                    }
                }
                visited.push(hit.unit_id.clone());
                result.push(hit);
            }
            weights = next;
        }
        tx.commit().await?;
        Ok(result)
    }

    #[tracing::instrument(skip_all)]
    async fn candidates(
        &self,
        scope: IndexScope<'_>,
        vector: Option<&[f32]>,
        profile: Option<&EmbeddingProfile>,
    ) -> Result<Candidates> {
        let parameters = scope.input.parameters();
        ensure!(
            vector.is_some() == profile.is_some(),
            "Query and embedding profile must be paired"
        );
        let mut tx = self.database.tenant(scope.tenant).await?;
        let (bm25,diskann): (bool,bool) = sqlx::query_as("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_textsearch'), EXISTS(SELECT 1 FROM pg_extension WHERE extname='vectorscale')").fetch_one(&mut *tx).await?;
        // Corpus-wide term statistics and approximate neighbor selection
        // can depend on unrelated files even with a filtered result set.
        let bm25 = bm25 && !parameters.isolated;
        let diskann = diskann && !parameters.isolated;
        let mut hits = Vec::<SearchHit>::new();
        let mut lexical = Vec::new();
        let mut dense = Vec::new();
        let mut facts = Vec::<FactHit>::new();
        if parameters.mode != SearchMode::Semantic {
            let lexical_score = if bm25 {
                "u.text <@> to_bm25query($9,'retrieval_units_bm25')"
            } else {
                "ts_rank_cd(to_tsvector('french',u.text),websearch_to_tsquery('french',$9))::float8"
            };
            let sql = format!(
                "SELECT jsonb_build_object({HIT},'similarity',NULL,'rankScore',({lexical_score})) {SCOPE} ORDER BY ({lexical_score}) {}, u.id, u.revision LIMIT 64",
                if bm25 { "ASC" } else { "DESC" }
            );

            let rows = scoped(&sql, scope).fetch_all(&mut *tx).await?;
            for value in rows {
                let hit: SearchHit = serde_json::from_value(value)?;
                if (bm25 && hit.rank_score < 0.) ||
                    (!bm25 && hit.rank_score > 0.)
                {
                    lexical.push(hit.unit_id.clone());
                    hits.push(hit);
                }
            }
        }
        if let (Some(vector), Some(profile)) = (vector, profile) {
            ensure!(
                profile.metric() == "cosine" &&
                    profile.dimension() == vector.len() &&
                    parameters
                        .embedding_profile
                        .as_deref()
                        .is_none_or(|id| id == profile.space_id()) &&
                    !vector.is_empty() &&
                    vector.len() <= 4096 &&
                    vector.iter().all(|value| value.is_finite()),
                "Invalid query vector"
            );
            let use_pgvector =
                diskann && [1024, 2048, 2560, 4096].contains(&vector.len());
            let distance = if use_pgvector {
                format!(
                    "f.ann_{0} <=> ($12::real[]::vector({0}))",
                    vector.len()
                )
            } else {
                "1-retrieval_cosine(f.embedding,$12::real[])".into()
            };
            let similarity = format!("1-({distance})");
            let condition = format!(
                " AND f.profile_id=$11 AND f.index_execution_id=$13 AND f.dimensions=cardinality($12::real[]){}",
                if use_pgvector {
                    format!(" AND f.dimensions={}", vector.len())
                } else {
                    String::new()
                }
            );
            let vector_scope = SCOPE.replacen("FROM retrieval_units u", "FROM retrieval_units u JOIN retrieval_features f ON f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision",1);
            let sql = format!(
                "SELECT jsonb_build_object({HIT},'similarity',({similarity}),'rankScore',0.) {vector_scope}{condition} AND f.ordinal=-1 ORDER BY ({distance}) ASC, u.id, u.revision LIMIT 64"
            );
            for value in scoped(&sql, scope)
                .bind(profile.space_id())
                .bind(vector)
                .bind(profile.index().execution_id())
                .fetch_all(&mut *tx)
                .await?
            {
                let hit: SearchHit = serde_json::from_value(value)?;
                if hit.similarity.is_none_or(|score| {
                    score < parameters.min_similarity.unwrap_or(0.3)
                }) {
                    continue;
                }
                dense.push(hit.unit_id.clone());
                if let Some(existing) =
                    hits.iter_mut().find(|item| item.unit_id == hit.unit_id)
                {
                    existing.similarity = hit.similarity;
                } else {
                    hits.push(hit);
                }
            }
            if parameters.mode == SearchMode::Hipporag2 {
                let sql = format!(
                    "SELECT jsonb_build_object('passage_id',u.id,'ordinal',f.ordinal,'fact',u.facts->f.ordinal,'similarity',({similarity})) {vector_scope}{condition} AND f.ordinal>=0 ORDER BY ({distance}) ASC, u.id, u.revision, f.ordinal LIMIT 64"
                );
                for value in scoped(&sql, scope)
                    .bind(profile.space_id())
                    .bind(vector)
                    .bind(profile.index().execution_id())
                    .fetch_all(&mut *tx)
                    .await?
                {
                    let fact: FactHit = serde_json::from_value(value)?;
                    if fact.similarity >=
                        parameters.min_similarity.unwrap_or(0.3)
                    {
                        facts.push(fact);
                    }
                }
            }
        }
        tx.commit().await?;
        Ok(Candidates {
            hits,
            lexical,
            dense,
            facts,
            lexical_backend: if bm25 { "bm25" } else { "postgres_text" }
                .into(),
        })
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/document_persistence/mod.rs"]
mod tests;
