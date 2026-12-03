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

const SCOPE: &str = "FROM retrieval_units u JOIN pengolo_records r ON r.tenant_id=u.tenant_id AND r.kind='file' AND r.id=u.source_id WHERE u.tenant_id=$1 AND $9::text IS NOT NULL AND r.data->>'status'='ready' AND r.expires_at>$8 AND u.source_checksum=r.data->>'checksum' AND u.revision=r.data#>>'{retrieval,revision}' AND (($3::text IS NULL AND r.project_id IS NULL AND r.owner_id=$2) OR ($3::text IS NOT NULL AND r.project_id=$3)) AND (cardinality($4::text[])=0 OR r.id=ANY($4)) AND (cardinality($5::text[])=0 OR r.data->>'mime'=ANY($5)) AND ($6::bigint IS NULL OR r.updated_at >= $6) AND ($7::bigint IS NULL OR r.updated_at <= $7)";
const HIT: &str = "'file',jsonb_build_object('id',r.id,'ownerId',r.owner_id,'projectId',r.project_id,'expiresAt',r.expires_at,'revision',r.revision,'updatedAt',r.updated_at,'data',r.data-'key'-'stagingKey'),'sourceId',u.source_id,'sourceChecksum',u.source_checksum,'unitId',u.id,'filename',r.data->>'name','mime',r.data->>'mime','text',u.text,'page',(u.location->>'page')::integer,'start',(u.location->>'start')::bigint,'end',(u.location->>'end')::bigint,'relevance',NULL,'graphScore',NULL,'facts',u.facts";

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
}

async fn activate_revision(
    tx: &mut sqlx::Transaction<'_, Postgres>,
    tenant: &str,
    job: &IndexJob,
    profile: Option<&str>,
    warnings: &[String],
) -> Result<()> {
    let live: Option<String> = sqlx::query_scalar("SELECT r.id FROM pengolo_records r JOIN retrieval_jobs j ON j.tenant_id=r.tenant_id AND j.source_id=r.id WHERE r.tenant_id=$1 AND r.kind='file' AND r.id=$2 AND r.data->>'checksum'=$3 AND r.data->>'status'='ready' AND r.expires_at>$4 AND j.lease=$5 AND j.lease_expires>$4 FOR UPDATE OF r,j")
            .bind(tenant).bind(&job.source_id).bind(&job.checksum).bind(now()).bind(&job.lease).fetch_optional(&mut **tx).await?;
    ensure!(live.is_some(), "Stale document indexing result");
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
            "SELECT DISTINCT jsonb_build_object({HIT},'similarity',NULL,'rankScore',0.) {scope_sql} AND EXISTS(SELECT 1 FROM jsonb_to_recordset($10) seed(entity_id text,event_id text) WHERE seed.entity_id=s.entity_id OR seed.event_id=s.event_id) ORDER BY 1 LIMIT 257"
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
            "SELECT DISTINCT jsonb_build_object('passage_id',u.id,'entity_id',s.entity_id,'event_id',s.event_id,'state_type',s.state_type) {scope_sql} AND u.id=ANY($10::text[]) ORDER BY 1 LIMIT 1025"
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
        let renewed=sqlx::query("UPDATE retrieval_jobs j SET lease_expires=$4+300000 FROM pengolo_records r WHERE j.tenant_id=$1 AND j.source_id=$2 AND j.lease=$3 AND j.lease_expires>$4 AND r.tenant_id=j.tenant_id AND r.kind='file' AND r.id=j.source_id AND r.data->>'checksum'=j.source_checksum AND r.expires_at>$4 AND r.data->>'status'='ready'").bind(tenant).bind(&job.source_id).bind(&job.lease).bind(now()).execute(&mut *tx).await?;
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
        let completed: Vec<String> = sqlx::query_scalar("SELECT id FROM retrieval_units WHERE tenant_id=$1 AND source_id=$2 AND revision=$3 AND enriched")
            .bind(tenant).bind(&source_id).bind(&revision).fetch_all(&mut *tx).await?;
        let profiles: Vec<String> = sqlx::query_scalar("SELECT DISTINCT f.profile_id FROM retrieval_features f JOIN retrieval_units u ON u.tenant_id=f.tenant_id AND u.id=f.unit_id AND u.revision=f.revision WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3 AND u.enriched LIMIT 2")
            .bind(tenant).bind(&source_id).bind(&revision).fetch_all(&mut *tx).await?;
        ensure!(profiles.len() <= 1, "Resumed embedding profiles disagree");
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
            profile: profiles.into_iter().next(),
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
        profile: Option<&str>,
    ) -> Result<()> {
        validate_index(&job.source_id, units, features)?;
        ensure!(
            features.is_empty() ||
                profile.is_some_and(|profile| profile.len() == 64 &&
                    profile
                        .bytes()
                        .all(|byte| byte.is_ascii_hexdigit())),
            "Invalid indexing profile"
        );

        // SQLx encodes bind arguments eagerly. Prepare the borrowed slices
        // before taking either the job or its source row lock.
        let identifiers: Vec<&str> =
            units.iter().map(|unit| unit.id.as_str()).collect();
        let write_units = sqlx::query("INSERT INTO retrieval_units(tenant_id,source_id,source_checksum,revision,id,ordinal,text,location,facts) SELECT $1,$2,$3,$4,x.id,x.ordinal,x.text,jsonb_build_object('start',x.start,'end',x.\"end\",'page',x.page),x.facts FROM jsonb_to_recordset($5) AS x(id text,ordinal integer,text text,start bigint,\"end\" bigint,page integer,facts jsonb) ON CONFLICT(tenant_id,id,revision) DO UPDATE SET facts=EXCLUDED.facts,enriched=false")
            .bind(tenant).bind(&job.source_id).bind(&job.checksum).bind(&job.revision).bind(Json(units));
        let write_features = (!features.is_empty()).then(|| {
            sqlx::query("INSERT INTO retrieval_features(tenant_id,unit_id,revision,ordinal,profile_id,embedding) SELECT $1,x.unit_id,$2,x.ordinal,$3,x.embedding FROM jsonb_to_recordset($4) AS x(unit_id text,ordinal integer,embedding real[]) ON CONFLICT(tenant_id,unit_id,revision,ordinal) DO UPDATE SET embedding=EXCLUDED.embedding,profile_id=EXCLUDED.profile_id")
                .bind(tenant).bind(&job.revision).bind(profile).bind(Json(features))
        });

        let mut tx = self.database.tenant(tenant).await?;
        let active: Option<String> = sqlx::query_scalar("SELECT j.source_id FROM retrieval_jobs j JOIN pengolo_records r ON r.tenant_id=j.tenant_id AND r.kind='file' AND r.id=j.source_id WHERE j.tenant_id=$1 AND j.source_id=$2 AND j.lease=$3 AND j.lease_expires>$4 AND r.expires_at>$4 AND r.data->>'checksum'=$5 AND r.data->>'status'='ready' FOR UPDATE OF j,r").bind(tenant).bind(&job.source_id).bind(&job.lease).bind(now()).bind(&job.checksum).fetch_optional(&mut *tx).await?;
        ensure!(active.is_some(), "Indexing lease or source expired");
        write_units.execute(&mut *tx).await?;
        sqlx::query("UPDATE retrieval_units SET phrases=ARRAY(SELECT DISTINCT lower(phrase.value) FROM jsonb_array_elements(facts) fact CROSS JOIN LATERAL (VALUES(fact->>'subject'),(fact->>'object')) phrase(value)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3 AND id=ANY($4::text[])").bind(tenant).bind(&job.source_id).bind(&job.revision).bind(&identifiers).execute(&mut *tx).await?;
        sqlx::query("DELETE FROM retrieval_features f USING retrieval_units u WHERE f.tenant_id=$1 AND u.tenant_id=f.tenant_id AND u.id=f.unit_id AND u.revision=f.revision AND u.source_id=$2 AND u.revision=$3 AND u.id=ANY($4::text[]) AND f.ordinal>=jsonb_array_length(u.facts)")
            .bind(tenant).bind(&job.source_id).bind(&job.revision).bind(&identifiers).execute(&mut *tx).await?;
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
    ) -> Result<()> {
        let identifiers: Vec<&str> =
            units.iter().map(|unit| unit.id.as_str()).collect();
        let mut tx = self.database.tenant(tenant).await?;
        let active: Option<String> = sqlx::query_scalar("SELECT source_id FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2 AND lease=$3 AND lease_expires>$4 FOR UPDATE")
            .bind(tenant).bind(&job.source_id).bind(&job.lease).bind(now()).fetch_optional(&mut *tx).await?;
        ensure!(active.is_some(), "Index completion lease lost");
        let result = sqlx::query("UPDATE retrieval_units u SET enriched=true WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3 AND u.id=ANY($4) AND (SELECT count(*) FROM retrieval_features f WHERE f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision)=1+jsonb_array_length(u.facts)")
            .bind(tenant).bind(&job.source_id).bind(&job.revision).bind(&identifiers).execute(&mut *tx).await?;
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
        activate_revision(
            &mut tx,
            tenant,
            job,
            job.profile.as_deref(),
            warnings,
        )
        .await?;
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
            matches!(code, "unsupported" | "unavailable" | "invalid"),
            "Invalid indexing failure"
        );
        let mut tx = self.database.tenant(tenant).await?;
        // An expired attempt cannot change the retry schedule or publish a
        // terminal failure, even while its old lease token is still stored.
        let attempts: Option<i32> = sqlx::query_scalar(
            "UPDATE retrieval_jobs
             SET lease=NULL,lease_expires=0,
                 next_attempt=$4+least(3600000,(1000*power(2,attempts))::bigint)
             WHERE tenant_id=$1 AND source_id=$2 AND lease=$3 AND lease_expires>$4
             RETURNING attempts",
        )
        .bind(tenant)
        .bind(&job.source_id)
        .bind(&job.lease)
        .bind(now())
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
            let score = "(SELECT sum(weight.value::float8)/sqrt(greatest(cardinality(u.phrases),1)) FROM jsonb_each_text($11::jsonb) weight WHERE weight.key=ANY(u.phrases))";
            let sql = format!(
                "SELECT jsonb_build_object({HIT},'similarity',NULL,'rankScore',COALESCE({score},0.)) {SCOPE} AND (u.phrases && $10::text[] OR u.id=ANY($12::text[])) AND NOT (u.id=ANY($13::text[])) ORDER BY (u.id=ANY($12::text[])) DESC,COALESCE({score},0.) DESC,u.id,u.revision LIMIT $14"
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
        profile: Option<&str>,
    ) -> Result<Candidates> {
        let parameters = scope.input.parameters();
        let mut tx = self.database.tenant(scope.tenant).await?;
        let (bm25,diskann): (bool,bool) = sqlx::query_as("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='pg_textsearch'), EXISTS(SELECT 1 FROM pg_extension WHERE extname='vectorscale')").fetch_one(&mut *tx).await?;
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
                !vector.is_empty() &&
                    vector.len() <= 4096 &&
                    vector.iter().all(|value| value.is_finite()),
                "Invalid query vector"
            );
            let use_ann =
                diskann && [1024, 2048, 2560, 4096].contains(&vector.len());
            let distance = if use_ann {
                format!(
                    "f.ann_{0} <=> ($11::real[]::vector({0}))",
                    vector.len()
                )
            } else {
                "1-retrieval_cosine(f.embedding,$11::real[])".into()
            };
            let similarity = format!("1-({distance})");
            let condition = format!(
                " AND f.profile_id=$10 AND f.dimensions=cardinality($11::real[]){}",
                if use_ann {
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
                .bind(profile)
                .bind(vector)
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
                    .bind(profile)
                    .bind(vector)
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
mod tests {
    use anyhow::{Context, Result};
    use serde_json::json;
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;

    use super::*;
    use crate::adapters::outbound::database::pengolo::PgPengoloStore;
    use crate::application::ports::pengolo_store::{Collection, PengoloStore};
    use crate::domain::document_retrieval::SearchInput;
    use crate::domain::pengolo::Record;

    #[tokio::test]
    async fn document_candidate_plans_compare_indexed_tie_breakers()
    -> Result<()> {
        use testcontainers_modules::testcontainers::GenericImage;
        use testcontainers_modules::testcontainers::core::{
            IntoContainerPort, WaitFor,
        };

        let container = GenericImage::new(
            "ghcr.io/aeluin-technologies/galadril-database",
            "latest",
        )
        .with_exposed_port(5432.tcp())
        .with_wait_for(WaitFor::message_on_stderr(
            "database system is ready to accept connections",
        ))
        .with_wait_for(WaitFor::message_on_stderr(
            "database system is ready to accept connections",
        ))
        .with_env_var("POSTGRES_PASSWORD", "postgres")
        .start()
        .await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?,
        ))
        .await?;
        let mut tx = database.tenant("tenant_a").await?;
        let extensions: i64 = sqlx::query_scalar(
            "SELECT count(*) FROM pg_extension WHERE extname IN ('pg_textsearch', 'vectorscale')",
        )
        .fetch_one(&mut *tx)
        .await?;
        assert_eq!(
            extensions, 2,
            "Both extension-backed paths must be exercised"
        );

        sqlx::raw_sql(r#"
            INSERT INTO pengolo_records
                (tenant_id, kind, id, owner_id, expires_at, revision, updated_at, data)
            VALUES ('tenant_a', 'file', repeat('a',32), 'alice', 9223372036854775807,
                    1, 0, jsonb_build_object('status','ready','checksum','fixture',
                        'retrieval',jsonb_build_object('revision',repeat('b',32))));
            INSERT INTO retrieval_units
                (tenant_id, source_id, source_checksum, revision, id, ordinal, text, location, facts)
            SELECT 'tenant_a', repeat('a',32), 'fixture', repeat('b',32),
                   lpad(to_hex(i),64,'0'), i,
                   CASE WHEN i % 4 = 0 THEN 'charte de procédure' ELSE 'contrat' END,
                   '{}', '[{"subject":"charte","predicate":"décrit","object":"procédure"},{"subject":"contrat","predicate":"fixe","object":"conditions"}]'::jsonb
            FROM generate_series(1,1024) i;
            INSERT INTO retrieval_features
                (tenant_id, unit_id, revision, ordinal, profile_id, embedding)
            SELECT 'tenant_a', lpad(to_hex(i),64,'0'), repeat('b',32), ordinal, repeat('c',64),
                   ARRAY[(i % 16 + 1)::real] || array_fill(1::real,ARRAY[1023])
            FROM generate_series(1,1024) i
            CROSS JOIN generate_series(-1,1) ordinal;
            ANALYZE pengolo_records;
            ANALYZE retrieval_units;
            ANALYZE retrieval_features;
        "#)
        .execute(&mut *tx)
        .await?;

        let input = SearchInput::parse(json!({"query":"charte"}))?;
        let scope = || IndexScope {
            tenant: "tenant_a",
            owner: "alice",
            input: &input,
        };
        let score = "u.text <@> to_bm25query($9,'retrieval_units_bm25')";
        let distance = "f.ann_1024 <=> ($11::real[]::vector(1024))";
        let vector_scope = SCOPE.replacen(
            "FROM retrieval_units u",
            "FROM retrieval_units u JOIN retrieval_features f ON f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision",
            1,
        );
        let profile = "c".repeat(64);
        let embedding = [1_f32; 1024];

        for (order, tie_breaker) in
            [("previous", ""), ("total", ", u.id, u.revision")]
        {
            let lexical = format!(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                 SELECT jsonb_build_object({HIT},'similarity',NULL,'rankScore',({score}))
                 {SCOPE} ORDER BY ({score}) ASC{tie_breaker} LIMIT 64"
            );
            let plan = scoped(&lexical, scope()).fetch_one(&mut *tx).await?;
            eprintln!("document bm25 {order} order: {plan}");

            let semantic = format!(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                 SELECT jsonb_build_object({HIT},'similarity',1-({distance}),'rankScore',0.)
                 {vector_scope} AND f.profile_id=$10 AND f.dimensions=cardinality($11::real[])
                 AND f.dimensions=1024 AND f.ordinal=-1
                 ORDER BY ({distance}) ASC{tie_breaker} LIMIT 64"
            );
            let plan = scoped(&semantic, scope())
                .bind(&profile)
                .bind(embedding.as_slice())
                .fetch_one(&mut *tx)
                .await?;
            eprintln!("document diskann {order} order: {plan}");

            let fact_tie_breaker = if tie_breaker.is_empty() {
                ""
            } else {
                ", f.ordinal"
            };
            let facts = format!(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                 SELECT jsonb_build_object('passage_id',u.id,'ordinal',f.ordinal,
                     'fact',u.facts->f.ordinal,'similarity',1-({distance}))
                 {vector_scope} AND f.profile_id=$10 AND f.dimensions=cardinality($11::real[])
                 AND f.dimensions=1024 AND f.ordinal>=0
                 ORDER BY ({distance}) ASC{tie_breaker}{fact_tie_breaker} LIMIT 64"
            );
            let plan = scoped(&facts, scope())
                .bind(&profile)
                .bind(embedding.as_slice())
                .fetch_one(&mut *tx)
                .await?;
            eprintln!("document diskann-facts {order} order: {plan}");
        }
        tx.rollback().await?;
        Ok(())
    }

    #[tokio::test]
    async fn claims_skip_locked_jobs_and_expired_failures_preserve_retry()
    -> Result<()> {
        use std::time::Duration;

        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{}:{}/postgres",
                container.get_host().await?,
                container.get_host_port_ipv4(5432).await?,
            ),
            3,
        )
        .await?;
        database.verify_security().await?;
        let files = PgPengoloStore::new(database.clone());
        let index = PgDocumentIndex::new(database);
        let first = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: Some(now() + 120_000),
            revision: 1,
            updated_at: 0,
            data: json!({"status":"ready","checksum":"fixture"}),
        };
        let second = Record {
            id: "b".repeat(32),
            ..first.clone()
        };
        for (tenant, file) in [
            ("tenant_a", &first),
            ("tenant_a", &second),
            ("tenant_b", &first),
        ] {
            files
                .save(tenant, Collection::File, file, false, None)
                .await?;
            index.enqueue(tenant, &file.id).await?;
        }

        let mut locked = index.database.tenant("tenant_a").await?;
        sqlx::query("SELECT source_id FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2 FOR UPDATE")
            .bind("tenant_a").bind(&first.id).fetch_one(&mut *locked).await?;
        let (skipped, independent) =
            tokio::time::timeout(Duration::from_secs(3), async {
                tokio::try_join!(
                    index.claim("tenant_a"),
                    index.claim("tenant_b")
                )
            })
            .await
            .context("Claims waited on an unrelated locked job")??;
        let skipped = skipped.context("Missing unlocked tenant job")?;
        assert_eq!(skipped.source_id, second.id);
        let independent =
            independent.context("Missing independent tenant job")?;
        assert_eq!(independent.source_id, first.id);
        locked.rollback().await?;

        let unit = Unit {
            id: "d".repeat(64),
            ordinal: 0,
            text: "preuve".into(),
            start: 0,
            end: 6,
            page: None,
            facts: Vec::new(),
        };
        let feature = Feature {
            unit_id: unit.id.clone(),
            ordinal: -1,
            embedding: vec![0.1, -0.75],
        };
        index
            .stage(
                "tenant_a",
                &skipped,
                std::slice::from_ref(&unit),
                std::slice::from_ref(&feature),
                Some(&"c".repeat(64)),
            )
            .await?;
        let mut transaction = index.database.tenant("tenant_a").await?;
        let stored: (String, Option<i32>, Vec<f32>) = sqlx::query_as(
            "SELECT u.text,(u.location->>'page')::integer,f.embedding
             FROM retrieval_units u JOIN retrieval_features f
               ON f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision
             WHERE u.tenant_id=$1 AND u.source_id=$2 AND u.revision=$3",
        )
        .bind("tenant_a").bind(&second.id).bind(&skipped.revision)
        .fetch_one(&mut *transaction).await?;
        transaction.commit().await?;
        assert_eq!(stored, (unit.text, None, feature.embedding));

        let expired = index
            .claim("tenant_a")
            .await?
            .context("Missing released job")?;
        assert_eq!(expired.source_id, first.id);
        let mut transaction = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_jobs SET lease_expires=0,attempts=8 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a").bind(&first.id).execute(&mut *transaction).await?;
        transaction.commit().await?;
        index.fail("tenant_a", &expired, "unavailable").await?;

        let mut transaction = index.database.tenant("tenant_a").await?;
        let queue: (Option<String>, i64) = sqlx::query_as(
            "SELECT lease,next_attempt FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
        )
        .bind("tenant_a").bind(&first.id).fetch_one(&mut *transaction).await?;
        transaction.commit().await?;
        assert_eq!(queue, (Some(expired.lease.clone()), 0));
        let file = files
            .get("tenant_a", Collection::File, &first.id, false)
            .await?
            .context("Missing source after lease expiry")?;
        assert!(file.data.get("retrieval").is_none());
        index.renew("tenant_b", &independent).await?;
        index.enqueue("tenant_a", &first.id).await?;
        let retry = index
            .claim("tenant_a")
            .await?
            .context("Missing job after explicit retry")?;
        assert_eq!(retry.source_id, first.id);
        assert_ne!(retry.lease, expired.lease);
        Ok(())
    }

    #[tokio::test]
    async fn document_index_is_tenant_scoped_published_and_bound_to_live_source_content()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let files = PgPengoloStore::new(database.clone());
        let index = PgDocumentIndex::new(database);
        let file = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: Some(now() + 60000),
            revision: 1,
            updated_at: 0,
            data: json!({"name":"unknown.txt","mime":"text/plain","checksum":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","status":"ready"}),
        };
        for tenant in ["tenant_a", "tenant_b"] {
            files
                .save(tenant, Collection::File, &file, false, None)
                .await?;
            index.enqueue(tenant, &file.id).await?;
        }
        let mut exhausted = index.database.tenant("tenant_b").await?;
        sqlx::query("UPDATE retrieval_jobs SET attempts=8,next_attempt=$2,lease='active',lease_expires=$2,progress=jsonb_build_object('stage','embedding','percent',65) WHERE tenant_id=$1")
            .bind("tenant_b").bind(now()+60000).execute(&mut *exhausted).await?;
        exhausted.commit().await?;
        index.enqueue("tenant_b", &file.id).await?;
        assert!(index.claim("tenant_b").await?.is_none());
        let mut exhausted = index.database.tenant("tenant_b").await?;
        sqlx::query("UPDATE retrieval_jobs SET lease=NULL,lease_expires=0 WHERE tenant_id=$1")
            .bind("tenant_b")
            .execute(&mut *exhausted)
            .await?;
        exhausted.commit().await?;
        index.enqueue("tenant_b", &file.id).await?;
        assert!(
            index.claim("tenant_b").await?.is_some(),
            "An explicit retry must restart an exhausted indexing job"
        );
        let (left, right) = tokio::try_join!(
            index.claim("tenant_a"),
            index.claim("tenant_a"),
        )?;
        let job = match (left, right) {
            (Some(job), None) | (None, Some(job)) => job,
            _ => anyhow::bail!("Expected exactly one lease for the document"),
        };
        index.enqueue("tenant_a", &file.id).await?;
        assert!(index.claim("tenant_a").await?.is_none());
        index.renew("tenant_a", &job).await?;
        let mut stale = job.clone();
        stale.lease = "f".repeat(32);
        assert!(index.renew("tenant_a", &stale).await.is_err());
        let mut final_attempt = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_jobs SET attempts=8 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a").bind(&job.source_id).execute(&mut *final_attempt).await?;
        final_attempt.commit().await?;

        index.fail("tenant_a", &stale, "unavailable").await?;
        let mut current_attempt = index.database.tenant("tenant_a").await?;
        let stale_failure_published: bool = sqlx::query_scalar(
            "SELECT COALESCE(data#>>'{retrieval,status}'='failed', false)
             FROM pengolo_records WHERE tenant_id=$1 AND kind='file' AND id=$2",
        )
        .bind("tenant_a").bind(&job.source_id).fetch_one(&mut *current_attempt).await?;
        assert!(!stale_failure_published);
        sqlx::query("UPDATE retrieval_jobs SET attempts=1 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a").bind(&job.source_id).execute(&mut *current_attempt).await?;
        current_attempt.commit().await?;
        index
            .progress(
                "tenant_a",
                &job,
                crate::domain::document_retrieval::IndexStage::Parsing,
                10,
            )
            .await?;
        assert!(
            index
                .progress(
                    "tenant_a",
                    &stale,
                    crate::domain::document_retrieval::IndexStage::Parsing,
                    10
                )
                .await
                .is_err()
        );
        let page = files
            .list_scoped(
                crate::application::ports::pengolo_store::RecordQuery {
                    tenant: "tenant_a",
                    collection: Collection::File,
                    project: None,
                    owner: "alice",
                    search: "",
                    after: None,
                    limit: 50,
                },
            )
            .await?;
        let progress = page
            .first()
            .context("Missing library file")?
            .data
            .get("indexing")
            .context("Missing indexing progress")?;
        assert_eq!(progress, &json!({"stage":"parsing","percent":10}));
        let page = files
            .list_scoped(
                crate::application::ports::pengolo_store::RecordQuery {
                    tenant: "tenant_b",
                    collection: Collection::File,
                    project: None,
                    owner: "alice",
                    search: "",
                    after: None,
                    limit: 50,
                },
            )
            .await?;
        assert_eq!(
            page.first()
                .context("Missing tenant file")?
                .data
                .get("indexing"),
            Some(&json!({"stage":"queued","percent":0}))
        );
        let text = "La charte prévoit une procédure en cas d’irrégularité";
        let units = vec![Unit {
            id: "b".repeat(64),
            ordinal: 0,
            text: text.into(),
            start: 0,
            end: i64::try_from(text.chars().count())?,
            page: Some(1),
            facts: Vec::new(),
        }];
        let features = vec![Feature {
            unit_id: "b".repeat(64),
            ordinal: -1,
            embedding: vec![1., 0.],
        }];
        index
            .stage("tenant_a", &job, &units, &features, Some(&"c".repeat(64)))
            .await?;
        let input = SearchInput::parse(json!({"query":"charte"}))?;
        let read = || IndexScope {
            tenant: "tenant_a",
            owner: "alice",
            input: &input,
        };
        assert!(index.candidates(read(), None, None).await?.hits.is_empty());
        index
            .checkpoint("tenant_a", &job, &["enrichment_pending".into()])
            .await?;
        assert_eq!(index.candidates(read(), None, None).await?.hits.len(), 1);
        assert!(index.checkpoint("tenant_a", &stale, &[]).await.is_err());
        index.complete("tenant_a", &job, &units).await?;
        index
            .progress("tenant_a", &job, IndexStage::Embedding, 65)
            .await?;
        index.fail("tenant_a", &job, "unavailable").await?;
        let mut retry_tx = index.database.tenant("tenant_a").await?;
        sqlx::query(
            "UPDATE retrieval_jobs SET next_attempt=0 WHERE tenant_id=$1",
        )
        .bind("tenant_a")
        .execute(&mut *retry_tx)
        .await?;
        sqlx::query("UPDATE retrieval_units SET location=jsonb_set(location,'{start}',to_jsonb('invalid'::text)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3")
            .bind("tenant_a").bind(&job.source_id).bind(&job.revision).execute(&mut *retry_tx).await?;
        retry_tx.commit().await?;
        assert!(index.claim("tenant_a").await.is_err());
        let mut restore = index.database.tenant("tenant_a").await?;
        let remains_unclaimed: bool = sqlx::query_scalar(
            "SELECT lease IS NULL FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
        )
        .bind("tenant_a").bind(&job.source_id).fetch_one(&mut *restore).await?;
        assert!(
            remains_unclaimed,
            "Malformed checkpoint must roll back its claim"
        );
        sqlx::query("UPDATE retrieval_units SET location=jsonb_set(location,'{start}',to_jsonb(0::bigint)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3")
            .bind("tenant_a").bind(&job.source_id).bind(&job.revision).execute(&mut *restore).await?;
        restore.commit().await?;
        let resumed = index
            .claim("tenant_a")
            .await?
            .context("Missing resumed job")?;
        assert_ne!(resumed.lease, job.lease);
        assert_eq!(resumed.revision, job.revision);
        assert_eq!(
            resumed
                .units
                .as_ref()
                .context("Missing parsed checkpoint")?
                .len(),
            1
        );
        assert!(
            resumed
                .completed
                .contains(&units.first().context("Missing unit")?.id)
        );
        assert_eq!(resumed.profile.as_deref(), Some("c".repeat(64).as_str()));
        assert!(
            index
                .stage("tenant_a", &job, &units, &[], None)
                .await
                .is_err()
        );
        index
            .progress("tenant_a", &resumed, IndexStage::Parsing, 10)
            .await?;
        let mut progress_tx = index.database.tenant("tenant_a").await?;
        let progress: Value = sqlx::query_scalar(
            "SELECT progress FROM retrieval_jobs WHERE tenant_id=$1",
        )
        .bind("tenant_a")
        .fetch_one(&mut *progress_tx)
        .await?;
        assert_eq!(progress, json!({"stage":"parsing","percent":65}));
        progress_tx.commit().await?;
        let job = resumed;
        let mut enriched_units = units.clone();
        enriched_units
            .first_mut()
            .context("Missing enrichment fixture")?
            .facts
            .push(crate::domain::document_retrieval::Fact {
                subject: "charte".into(),
                predicate: "prévoit".into(),
                object: "procédure".into(),
            });
        let mut old_features = features.clone();
        old_features.push(Feature {
            unit_id: "b".repeat(64),
            ordinal: 0,
            embedding: vec![0., 1.],
        });
        index
            .stage(
                "tenant_a",
                &job,
                &enriched_units,
                &old_features,
                Some(&"c".repeat(64)),
            )
            .await?;
        index.stage("tenant_a", &job, &units, &[], None).await?;
        let mut reset_tx = index.database.tenant("tenant_a").await?;
        let orphan_count: i64 = sqlx::query_scalar("SELECT count(*) FROM retrieval_features WHERE tenant_id=$1 AND revision=$2 AND ordinal>=0")
            .bind("tenant_a").bind(&job.revision).fetch_one(&mut *reset_tx).await?;
        assert_eq!(
            orphan_count, 0,
            "Replaced facts cannot retain unrelated vectors"
        );
        let enriched: bool = sqlx::query_scalar(
            "SELECT enriched FROM retrieval_units WHERE tenant_id=$1 AND revision=$2 LIMIT 1",
        )
        .bind("tenant_a")
        .bind(&job.revision)
        .fetch_one(&mut *reset_tx)
        .await?;
        assert!(!enriched, "Restaging must invalidate completion");
        reset_tx.commit().await?;
        index.renew("tenant_a", &job).await?;
        index
            .publish("tenant_a", &job, Some(&"c".repeat(64)), &[])
            .await?;
        let page = files
            .list_scoped(
                crate::application::ports::pengolo_store::RecordQuery {
                    tenant: "tenant_a",
                    collection: Collection::File,
                    project: None,
                    owner: "alice",
                    search: "",
                    after: None,
                    limit: 50,
                },
            )
            .await?;
        assert!(
            page.first()
                .context("Missing published file")?
                .data
                .get("indexing")
                .is_some_and(Value::is_null)
        );
        let mut tx = index.database.tenant("tenant_a").await?;
        for statement in [
            "CREATE TABLE eskg_events(tenant_id text,event_id text,event_time timestamptz,properties jsonb)",
            "CREATE TABLE entity_states(tenant_id text,entity_id text,event_id text,event_time timestamptz,state_type text)",
        ] {
            sqlx::query(statement).execute(&mut *tx).await?;
        }
        sqlx::query("INSERT INTO eskg_events VALUES('tenant_a','event',to_timestamp(1),jsonb_build_object('document_evidence',$1::jsonb))").bind(json!([{"source_id":file.id,"checksum":"0".repeat(64)}])).execute(&mut *tx).await?;
        sqlx::query("INSERT INTO entity_states VALUES('tenant_a','entity','event',to_timestamp(1),'legal'),('tenant_b','hidden','event',to_timestamp(1),'legal')").execute(&mut *tx).await?;
        tx.commit().await?;
        let passage_ids = ["b".repeat(64)];
        let links = index.graph_links(read(), &passage_ids).await?;
        assert_eq!(links.len(), 1);
        assert_eq!(
            links.first().map(|link| link.entity_id.as_str()),
            Some("entity")
        );
        assert_eq!(index.graph_expand(read(), &links).await?.len(), 1);
        for (tenant, owner) in [("tenant_a", "bob"), ("tenant_b", "alice")] {
            let other = IndexScope {
                tenant,
                owner,
                input: &input,
            };
            assert!(index.graph_links(other, &passage_ids).await?.is_empty());
            assert!(index.graph_expand(other, &links).await?.is_empty());
        }

        let unscoped_rows: i64 =
            sqlx::query_scalar("SELECT count(*) FROM retrieval_units")
                .fetch_one(index.database.system())
                .await?;
        assert_eq!(unscoped_rows, 0, "Tenant context leaked through the pool");
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query(
            "UPDATE eskg_events SET properties=jsonb_build_object('document_evidence',$1::jsonb)",
        )
        .bind(json!([{"source_id":file.id,"checksum":"1".repeat(64)}]))
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        assert!(
            index
                .graph_links(read(), &["b".repeat(64)])
                .await?
                .is_empty()
        );
        assert_eq!(
            index
                .candidates(read(), Some(&[1., 0.]), Some(&"c".repeat(64)))
                .await?
                .hits
                .len(),
            1
        );
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query(r#"
            INSERT INTO retrieval_units
                (tenant_id, source_id, source_checksum, revision, id, ordinal, text, location)
            SELECT tenant_id, source_id, source_checksum, revision, lpad(to_hex(n), 64, '0'),
                   n, text, location
            FROM retrieval_units CROSS JOIN generate_series(65, 1, -1) n
            WHERE tenant_id = $1 AND source_id = $2 AND revision = $3 AND ordinal = 0
        "#).bind("tenant_a").bind(&file.id).bind(&job.revision).execute(&mut *tx).await?;
        sqlx::query(r#"
            INSERT INTO retrieval_features (tenant_id, unit_id, revision, ordinal, profile_id, embedding)
            SELECT tenant_id, id, revision, -1, $4, ARRAY[1., 0.]::real[]
            FROM retrieval_units
            WHERE tenant_id = $1 AND source_id = $2 AND revision = $3 AND ordinal > 0
        "#).bind("tenant_a").bind(&file.id).bind(&job.revision).bind("c".repeat(64)).execute(&mut *tx).await?;
        tx.commit().await?;
        let tied = index
            .candidates(read(), Some(&[1., 0.]), Some(&"c".repeat(64)))
            .await?;
        let expected =
            (1..=64).map(|id| format!("{id:064x}")).collect::<Vec<_>>();
        assert_eq!(tied.lexical, expected);
        assert_eq!(tied.dense, expected);
        assert!(
            index
                .candidates(
                    IndexScope {
                        tenant: "tenant_b",
                        owner: "alice",
                        input: &input
                    },
                    None,
                    None
                )
                .await?
                .hits
                .is_empty()
        );
        assert!(
            index
                .candidates(
                    IndexScope {
                        tenant: "tenant_a",
                        owner: "bob",
                        input: &input
                    },
                    None,
                    None
                )
                .await?
                .hits
                .is_empty()
        );
        index.enqueue("tenant_a", &file.id).await?;
        let retry = index
            .claim("tenant_a")
            .await?
            .context("Missing retry job")?;
        index.stage("tenant_a", &retry, &units, &[], None).await?;
        index
            .publish(
                "tenant_a",
                &retry,
                None,
                &["embeddings_unavailable".into()],
            )
            .await?;
        assert!(!index.candidates(read(), None, None).await?.hits.is_empty());
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_jobs SET next_attempt=0 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a")
            .bind(&file.id)
            .execute(&mut *tx)
            .await?;
        tx.commit().await?;
        let blocked = index
            .claim("tenant_a")
            .await?
            .context("Missing authentication failure fixture")?;
        index
            .publish(
                "tenant_a",
                &blocked,
                None,
                &[
                    "graph_extraction_unavailable".into(),
                    "graph_extraction_unauthorized".into(),
                ],
            )
            .await?;
        let mut tx = index.database.tenant("tenant_a").await?;
        let exhausted: i32 = sqlx::query_scalar(
            "SELECT attempts FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
        )
        .bind("tenant_a")
        .bind(&file.id)
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        assert_eq!(
            exhausted, 8,
            "Invalid credentials require an explicit retry"
        );
        assert!(index.claim("tenant_a").await?.is_none());
        assert!(!index.candidates(read(), None, None).await?.hits.is_empty());
        index.enqueue("tenant_a", &file.id).await?;
        assert!(index.claim("tenant_a").await?.is_some());
        let mut changed = files
            .get("tenant_a", Collection::File, &file.id, false)
            .await?
            .context("Missing source")?;
        changed
            .data
            .as_object_mut()
            .context("Invalid fixture")?
            .insert("checksum".into(), json!("replacement"));
        files
            .save(
                "tenant_a",
                Collection::File,
                &changed,
                false,
                Some(changed.revision),
            )
            .await?;
        assert!(index.candidates(read(), None, None).await?.hits.is_empty());
        assert!(
            index
                .publish("tenant_a", &job, Some(&"c".repeat(64)), &[])
                .await
                .is_err()
        );
        Ok(())
    }
}
