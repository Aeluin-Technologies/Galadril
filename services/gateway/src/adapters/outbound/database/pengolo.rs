//! PostgreSQL workspace records are separated from expiring, unlogged
//! sessions.

use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};
use sqlx::{AssertSqlSafe, Postgres, Transaction};

use crate::adapters::outbound::database::connection::Database;
use crate::application::ports::access_store::{AccessStore, AccessTuple};
use crate::application::ports::conversation_store::EvidenceSource;
use crate::application::ports::pengolo_store::{
    Collection, MAX_SAVED_SIGNATURES, ObjectExpiry, PengoloObjects,
    PengoloStore, RecordQuery, Reservation, SignatureMetadata, StagedFile,
};
use crate::domain::pengolo::{
    OutputEvent, Record, SendInput, TEMPORARY_TTL_MS,
};

pub struct PgPengoloStore {
    // A row-locked promotion needs another connection for audit and IAM.
    // Leave pool headroom for both under concurrent scanner load.
    promotions: tokio::sync::Semaphore,
    database: Database,
}

// Table selectors are closed constants; every caller-controlled value is
// bound.
fn table(temporary: bool) -> &'static str {
    if temporary {
        "pengolo_ephemeral_records"
    } else {
        "pengolo_records"
    }
}
fn output_table(temporary: bool) -> &'static str {
    if temporary {
        "pengolo_ephemeral_output"
    } else {
        "pengolo_output"
    }
}
fn now() -> i64 {
    chrono::Utc::now().timestamp_millis()
}

impl PgPengoloStore {
    pub fn new(database: Database) -> Self {
        Self {
            database,
            promotions: tokio::sync::Semaphore::new(4),
        }
    }

    async fn signature_scope(
        &self,
        tenant: &str,
        owner: &str,
    ) -> Result<Transaction<'static, Postgres>> {
        let mut tx = self.database.tenant(tenant).await?;
        sqlx::query("SELECT set_config('app.signature_owner', $1, true)")
            .bind(owner)
            .execute(&mut *tx)
            .await?;
        Ok(tx)
    }

    async fn read(
        tx: &mut Transaction<'static, Postgres>,
        collection: Collection,
        id: &str,
        temporary: bool,
        lock: bool,
    ) -> Result<Option<Record>> {
        let query = format!(
            "SELECT jsonb_build_object('id',id,'ownerId',owner_id,'projectId',project_id,'expiresAt',expires_at,'revision',revision,'updatedAt',updated_at,'data',data) FROM {} WHERE kind=$1 AND id=$2 AND (expires_at IS NULL OR expires_at>$3) {}",
            table(temporary),
            if lock { "FOR UPDATE" } else { "" }
        );
        let value: Option<Value> =
            sqlx::query_scalar(AssertSqlSafe(query.as_str()))
                .bind(collection.as_str())
                .bind(id)
                .bind(now())
                .fetch_optional(&mut **tx)
                .await?;
        value
            .map(serde_json::from_value)
            .transpose()
            .context("Invalid workspace record")
    }

    async fn write(
        tx: &mut Transaction<'static, Postgres>,
        tenant: &str,
        collection: Collection,
        record: &Record,
        temporary: bool,
        expected: Option<i64>,
    ) -> Result<i64> {
        let updated_at = now();
        let result = if let Some(revision) = expected {
            sqlx::query(AssertSqlSafe(format!("UPDATE {} SET owner_id=$1,project_id=$2,expires_at=$3,data=$4,revision=revision+1,updated_at=$5 WHERE tenant_id=$6 AND kind=$7 AND id=$8 AND revision=$9", table(temporary))))
                .bind(&record.owner_id).bind(&record.project_id).bind(record.expires_at).bind(&record.data).bind(updated_at).bind(tenant).bind(collection.as_str()).bind(&record.id).bind(revision).execute(&mut **tx).await?
        } else {
            sqlx::query(AssertSqlSafe(format!("INSERT INTO {} (tenant_id,kind,id,owner_id,project_id,expires_at,revision,updated_at,data) VALUES ($1,$2,$3,$4,$5,$6,1,$7,$8)", table(temporary))))
                .bind(tenant).bind(collection.as_str()).bind(&record.id).bind(&record.owner_id).bind(&record.project_id).bind(record.expires_at).bind(updated_at).bind(&record.data).execute(&mut **tx).await?
        };
        ensure!(result.rows_affected() == 1, "Workspace revision conflict");
        if let Some(deadline) = record.expires_at {
            sqlx::query("INSERT INTO pengolo_retention(tenant_id,kind,id,temporary,expires_at,object_key,staging_key) VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT(tenant_id,kind,id,temporary) DO UPDATE SET expires_at=EXCLUDED.expires_at,object_key=EXCLUDED.object_key,staging_key=EXCLUDED.staging_key")
                .bind(tenant).bind(collection.as_str()).bind(&record.id).bind(temporary).bind(deadline).bind(if matches!(collection,Collection::File) {record.data.get("key").and_then(Value::as_str)} else {None}).bind(if matches!(collection,Collection::File) {record.data.get("stagingKey").and_then(Value::as_str)} else {None}).execute(&mut **tx).await?;
        }
        Ok(updated_at)
    }
}

#[async_trait::async_trait]
impl PengoloStore for PgPengoloStore {
    async fn signing_vault(
        &self,
        tenant: &str,
        owner: &str,
    ) -> Result<Option<String>> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let envelope = sqlx::query_scalar("SELECT envelope FROM pengolo_signing_vaults WHERE tenant_id=$1 AND owner_id=$2")
            .bind(tenant).bind(owner).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        Ok(envelope)
    }

    async fn create_signing_vault(
        &self,
        tenant: &str,
        owner: &str,
        envelope: &str,
    ) -> Result<bool> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let created = sqlx::query("INSERT INTO pengolo_signing_vaults (tenant_id, owner_id, envelope) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING")
            .bind(tenant).bind(owner).bind(envelope).execute(&mut *tx).await?.rows_affected() == 1;
        tx.commit().await?;
        Ok(created)
    }

    async fn signatures(
        &self,
        tenant: &str,
        owner: &str,
    ) -> Result<Vec<SignatureMetadata>> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let rows = sqlx::query_as("SELECT id, label, created_at, include_caption FROM pengolo_signatures WHERE tenant_id=$1 AND owner_id=$2 ORDER BY created_at DESC, id LIMIT $3")
            .bind(tenant).bind(owner).bind(MAX_SAVED_SIGNATURES).fetch_all(&mut *tx).await?;
        tx.commit().await?;
        Ok(rows)
    }

    async fn signature_trace(
        &self,
        tenant: &str,
        owner: &str,
        id: &str,
    ) -> Result<Option<Vec<u8>>> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let row = sqlx::query_scalar("SELECT sealed_trace FROM pengolo_signatures WHERE tenant_id=$1 AND owner_id=$2 AND id=$3")
            .bind(tenant).bind(owner).bind(id).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        Ok(row)
    }

    async fn create_signature(
        &self,
        tenant: &str,
        owner: &str,
        id: &str,
        label: &str,
        sealed_trace: &[u8],
    ) -> Result<SignatureMetadata> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        // A transaction lock keeps concurrent creations within the owner's
        // quota.
        sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended(jsonb_build_array($1::text,$2::text)::text,713060))")
            .bind(tenant).bind(owner).execute(&mut *tx).await?;
        let count: i64 = sqlx::query_scalar("SELECT count(*) FROM pengolo_signatures WHERE tenant_id=$1 AND owner_id=$2")
            .bind(tenant).bind(owner).fetch_one(&mut *tx).await?;
        ensure!(
            count < MAX_SAVED_SIGNATURES,
            "Saved signature limit reached"
        );
        let row = sqlx::query_as("INSERT INTO pengolo_signatures (tenant_id,owner_id,id,label,created_at,sealed_trace) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id,label,created_at,include_caption")
            .bind(tenant).bind(owner).bind(id).bind(label).bind(now()).bind(sealed_trace).fetch_one(&mut *tx).await?;
        tx.commit().await?;
        Ok(row)
    }

    async fn update_signature_caption(
        &self,
        tenant: &str,
        owner: &str,
        id: &str,
        include_caption: bool,
    ) -> Result<bool> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let updated = sqlx::query("UPDATE pengolo_signatures SET include_caption=$4 WHERE tenant_id=$1 AND owner_id=$2 AND id=$3")
            .bind(tenant).bind(owner).bind(id).bind(include_caption).execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(updated.rows_affected() == 1)
    }

    async fn delete_signature(
        &self,
        tenant: &str,
        owner: &str,
        id: &str,
    ) -> Result<bool> {
        let mut tx = self.signature_scope(tenant, owner).await?;
        let deleted = sqlx::query("DELETE FROM pengolo_signatures WHERE tenant_id=$1 AND owner_id=$2 AND id=$3")
            .bind(tenant).bind(owner).bind(id).execute(&mut *tx).await?.rows_affected() == 1;
        tx.commit().await?;
        Ok(deleted)
    }

    fn library_changes(
        &self,
    ) -> Result<
        tokio::sync::broadcast::Receiver<
            crate::application::ports::pengolo_store::LibraryChange,
        >,
    > {
        Ok(self.database.library_changes())
    }

    async fn promote_file(
        &self,
        tenant: &str,
        record: &Record,
        temporary: bool,
        file: &StagedFile<'_>,
        objects: &dyn PengoloObjects,
        release: Option<
            &dyn crate::application::ports::pengolo_store::DocumentRelease,
        >,
    ) -> Result<Record> {
        let _slot = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            self.promotions.acquire(),
        )
        .await
        .context("Promotion queue busy")??;
        let mut tx = self.database.tenant(tenant).await?;
        let mut current =
            Self::read(&mut tx, Collection::File, &record.id, temporary, true)
                .await?
                .context("File unavailable")?;
        ensure!(
            current.expires_at.is_some_and(|deadline| deadline > now()),
            "Upload reservation expired"
        );
        ensure!(
            current.owner_id == record.owner_id &&
                current.project_id == record.project_id,
            "File scope changed"
        );
        if current.data.get("status").and_then(Value::as_str) == Some("ready")
        {
            tx.commit().await?;
            return Ok(current);
        }
        ensure!(
            current.revision == record.revision &&
                current.data.get("status").and_then(Value::as_str) ==
                    Some("uploading"),
            "File revision conflict"
        );
        ensure!(
            current.data.get("uploadPolicy") ==
                record.data.get("uploadPolicy") &&
                (current.data.get("uploadPolicy").is_none() ||
                    release.is_some()),
            "Missing file policy"
        );
        let uploaded_at = objects.finalize(file).await?;
        if let Some(release) = release {
            release.release().await?;
        }
        ensure!(
            current.expires_at.is_some_and(|deadline| deadline > now()),
            "Upload reservation expired"
        );
        current.expires_at = Some(
            uploaded_at +
                if temporary {
                    TEMPORARY_TTL_MS
                } else if current
                    .data
                    .get("artifactTtlMs")
                    .and_then(Value::as_i64) ==
                    Some(7 * 24 * 60 * 60 * 1000)
                {
                    7 * 24 * 60 * 60 * 1000
                } else {
                    crate::domain::pengolo::NORMAL_TTL_MS
                },
        );
        current
            .data
            .as_object_mut()
            .context("Invalid file metadata")?
            .insert("status".into(), json!("ready"));
        current.updated_at = Self::write(
            &mut tx,
            tenant,
            Collection::File,
            &current,
            temporary,
            Some(record.revision),
        )
        .await?;
        current.revision += 1;
        if !temporary &&
            current
                .data
                .get("compilerConfidential")
                .and_then(Value::as_bool) !=
                Some(true)
        {
            sqlx::query("INSERT INTO retrieval_jobs(tenant_id,source_id,source_checksum) VALUES($1,$2,$3) ON CONFLICT(tenant_id,source_id) DO UPDATE SET source_checksum=EXCLUDED.source_checksum,attempts=0,next_attempt=0,lease=NULL,lease_expires=0,work_revision=NULL,progress='{\"stage\":\"queued\",\"percent\":0}'::jsonb")
                .bind(tenant).bind(&current.id).bind(current.data.get("checksum").and_then(Value::as_str).context("Missing file checksum")?).execute(&mut *tx).await?;
        }
        tx.commit().await?;
        Ok(current)
    }

    async fn refresh_file_retention(
        &self,
        tenant: &str,
        record: &Record,
        temporary: bool,
    ) -> Result<Record> {
        let mut tx = self.database.tenant(tenant).await?;
        // Match cleanup's file-then-retention lock order so a read cannot
        // revive an expired or deleted object, or lose its extension
        // to a stale sweep.
        let mut current =
            Self::read(&mut tx, Collection::File, &record.id, temporary, true)
                .await?
                .context("File unavailable")?;
        ensure!(
            current.owner_id == record.owner_id &&
                current.project_id == record.project_id &&
                current.data.get("key") == record.data.get("key") &&
                current.data.get("temporarySession") ==
                    record.data.get("temporarySession"),
            "File scope changed"
        );
        let accessed_at = now();
        ensure!(
            current
                .expires_at
                .is_some_and(|expiry| expiry > accessed_at) &&
                current.data.get("status").and_then(Value::as_str) ==
                    Some("ready"),
            "File unavailable"
        );
        if !temporary && current.data.get("artifactTtlMs").is_none() {
            let expiry = current
                .expires_at
                .context("Missing file expiration")?
                .max(
                    accessed_at
                        .saturating_add(crate::domain::pengolo::NORMAL_TTL_MS),
                );
            sqlx::query("UPDATE pengolo_records SET expires_at=$1 WHERE tenant_id=$2 AND kind='file' AND id=$3")
                .bind(expiry).bind(tenant).bind(&current.id).execute(&mut *tx).await?;
            let retained = sqlx::query("UPDATE pengolo_retention SET expires_at=$1 WHERE tenant_id=$2 AND kind='file' AND id=$3 AND NOT temporary")
                .bind(expiry).bind(tenant).bind(&current.id).execute(&mut *tx).await?;
            ensure!(
                retained.rows_affected() == 1,
                "File retention unavailable"
            );
            current.expires_at = Some(expiry);
        }
        tx.commit().await?;
        tracing::debug!(event.name = "pengolo.file.read", temporary);
        Ok(current)
    }

    #[tracing::instrument(skip_all)]
    async fn expire_file(
        &self,
        tenant: &str,
        record: &Record,
        temporary: bool,
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        // Background indexing and staging cleanup advance revisions without
        // changing authority. Recheck source identity under cleanup's file
        // lock.
        let mut current =
            Self::read(&mut tx, Collection::File, &record.id, temporary, true)
                .await?
                .context("File unavailable")?;
        ensure!(
            current.owner_id == record.owner_id &&
                current.project_id == record.project_id &&
                ["key", "checksum", "temporarySession"].iter().all(
                    |field| {
                        current.data.get(*field) == record.data.get(*field)
                    }
                ),
            "File scope changed"
        );
        current.expires_at = Some(now());
        current
            .data
            .as_object_mut()
            .context("Invalid file metadata")?
            .insert("status".into(), json!("deleted"));
        Self::write(
            &mut tx,
            tenant,
            Collection::File,
            &current,
            temporary,
            Some(current.revision),
        )
        .await?;
        tx.commit().await?;
        tracing::info!(event.name = "pengolo.file.expired", temporary);
        Ok(())
    }

    async fn purge_file(
        &self,
        tenant: &str,
        id: &str,
        temporary: bool,
        staging: bool,
        objects: &dyn PengoloObjects,
    ) -> Result<bool> {
        let mut tx = self.database.tenant(tenant).await?;
        // Lock the file before its retention row, matching promotion's lock
        // order. An expired UNLOGGED record may be absent after a
        // PostgreSQL crash.
        sqlx::query(AssertSqlSafe(format!("SELECT id FROM {} WHERE tenant_id=$1 AND kind='file' AND id=$2 FOR UPDATE", table(temporary))))
            .bind(tenant).bind(id).fetch_optional(&mut *tx).await?;
        let kind = if staging { "staging" } else { "file" };
        let pending: Option<(i64, Option<String>, Option<String>)> = sqlx::query_as("SELECT expires_at,object_key,staging_key FROM pengolo_retention WHERE tenant_id=$1 AND kind=$2 AND id=$3 AND temporary=$4 FOR UPDATE")
            .bind(tenant).bind(kind).bind(id).bind(temporary).fetch_optional(&mut *tx).await?;
        let Some((deadline, key, source)) = pending else {
            return Ok(false);
        };
        if deadline > now() {
            return Ok(false);
        }
        if !staging && let Some(key) = key {
            objects.delete(&key).await?;
        }
        if let Some(source) = source {
            objects.delete_staging(&source).await?;
        }
        if staging {
            sqlx::query(AssertSqlSafe(format!("UPDATE {} SET data=data-'stagingKey'-'stagingExpiresAt',revision=revision+1 WHERE tenant_id=$1 AND kind='file' AND id=$2", table(temporary))))
                .bind(tenant).bind(id).execute(&mut *tx).await?;
            sqlx::query("UPDATE pengolo_retention SET staging_key=NULL WHERE tenant_id=$1 AND kind='file' AND id=$2 AND temporary=$3")
                .bind(tenant).bind(id).bind(temporary).execute(&mut *tx).await?;
        } else {
            sqlx::query(AssertSqlSafe(format!(
                "DELETE FROM {} WHERE tenant_id=$1 AND kind='file' AND id=$2",
                table(temporary)
            )))
            .bind(tenant)
            .bind(id)
            .execute(&mut *tx)
            .await?;
        }
        sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND kind=$2 AND id=$3 AND temporary=$4")
            .bind(tenant).bind(kind).bind(id).bind(temporary).execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(true)
    }

    async fn reserve_file(
        &self,
        tenant: &str,
        record: &Record,
        temporary: bool,
    ) -> Result<Record> {
        let mut tx = self.database.tenant(tenant).await?;
        let session =
            record.data.get("temporarySession").and_then(Value::as_str);
        let scope = record.project_id.as_deref().unwrap_or(&record.owner_id);
        sqlx::query(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,59032))",
        )
        .bind(format!(
            "{tenant}/{temporary}/{scope}/{}",
            session.unwrap_or("")
        ))
        .execute(&mut *tx)
        .await?;
        if let Some(existing) =
            Self::read(&mut tx, Collection::File, &record.id, temporary, true)
                .await?
        {
            ensure!(
                existing.owner_id == record.owner_id &&
                    existing.project_id == record.project_id &&
                    [
                        "checksum",
                        "key",
                        "temporarySession",
                        "originalName",
                        "mime",
                        "size",
                        "privateContext",
                        "uploadContext",
                        "uploadPolicy"
                    ]
                    .iter()
                    .all(|field| existing.data.get(*field) ==
                        record.data.get(*field)),
                "File reservation conflict"
            );
            ensure!(
                existing.expires_at.is_some_and(|deadline| deadline > now()),
                "File reservation expired"
            );
            tx.commit().await?;
            return Ok(existing);
        }
        if record.data.get("uploadPolicy").is_some() {
            let size = record
                .data
                .get("size")
                .and_then(Value::as_i64)
                .context("Missing document size")?;
            super::upload_journal::check_capacity(
                &mut tx,
                tenant,
                &record.owner_id,
                size,
            )
            .await?;
            sqlx::query("INSERT INTO document_upload_charges(tenant_id,owner_id,reservation_id,bytes,expires_ms) VALUES($1,$2,$3,$4,$5)")
                .bind(tenant).bind(&record.owner_id).bind(&record.id).bind(size)
                .bind(record.expires_at.context("Missing reservation deadline")?).execute(&mut *tx).await?;
        }
        let names:Vec<String>=sqlx::query_scalar(AssertSqlSafe(format!("SELECT data->>'name' FROM {} WHERE tenant_id=$1 AND kind='file' AND project_id IS NOT DISTINCT FROM $2 AND ($2::text IS NOT NULL OR owner_id=$3) AND (data->>'temporarySession') IS NOT DISTINCT FROM $4 AND expires_at>$5 LIMIT 10000",table(temporary)))).bind(tenant).bind(&record.project_id).bind(&record.owner_id).bind(session).bind(now()).fetch_all(&mut *tx).await?;
        ensure!(names.len() < 10000, "Library file limit reached");
        let occupied =
            names.into_iter().map(|name| name.to_lowercase()).collect();
        let original = record
            .data
            .get("name")
            .and_then(Value::as_str)
            .context("Missing file name")?;
        let name =
            crate::domain::pengolo::available_file_name(original, &occupied)?;
        let mut saved = record.clone();
        saved
            .data
            .as_object_mut()
            .context("Invalid file metadata")?
            .insert("name".into(), json!(name));
        saved.updated_at = Self::write(
            &mut tx,
            tenant,
            Collection::File,
            &saved,
            temporary,
            None,
        )
        .await?;
        if let Some(deadline) =
            saved.data.get("stagingExpiresAt").and_then(Value::as_i64)
        {
            sqlx::query("INSERT INTO pengolo_retention(tenant_id,kind,id,temporary,expires_at,staging_key) VALUES($1,'staging',$2,$3,$4,$5)").bind(tenant).bind(&saved.id).bind(temporary).bind(deadline).bind(saved.data.get("stagingKey").and_then(Value::as_str)).execute(&mut *tx).await?;
        }
        tx.commit().await?;
        Ok(saved)
    }

    async fn save_project(
        &self,
        tenant: &str,
        record: &Record,
        expected: Option<i64>,
        access: &dyn AccessStore,
    ) -> Result<Record> {
        let lifecycle = self.database.tenant_lifecycle(tenant).await?;
        let previous = self
            .get(tenant, Collection::Project, &record.id, false)
            .await?;
        ensure!(
            previous.as_ref().map(|record| record.revision) == expected,
            "Project revision conflict"
        );
        ensure!(
            previous
                .as_ref()
                .is_none_or(|previous| previous.owner_id == record.owner_id),
            "Project ownership cannot change"
        );
        let roles = record
            .data
            .get("roles")
            .and_then(Value::as_array)
            .context("Invalid project roles")?;
        let mut tx = self.database.tenant(tenant).await?;
        for role in roles.iter().filter_map(Value::as_str) {
            let exists:bool=sqlx::query_scalar("SELECT EXISTS(SELECT 1 FROM iam_roles WHERE tenant_id=$1 AND role_name=$2 AND deleted_at IS NULL)").bind(tenant).bind(role).fetch_one(&mut *tx).await?;
            ensure!(exists, "Project role unavailable");
        }
        if let Some(previous) = &previous {
            let old_roles = previous
                .data
                .get("roles")
                .and_then(Value::as_array)
                .context("Invalid project roles")?
                .iter()
                .filter_map(Value::as_str)
                .collect::<Vec<_>>();
            let new_roles =
                roles.iter().filter_map(Value::as_str).collect::<Vec<_>>();
            // Expanding recipients upward also protects superiors who gained
            // access through a junior grant, including transitive inheritance.
            let revokes_superior: bool = sqlx::query_scalar(r#"
                WITH RECURSIVE superiors(role_name) AS (
                    SELECT edge.parent_role_name FROM iam_role_parents edge
                    JOIN iam_user_roles assignment ON assignment.tenant_id=edge.tenant_id AND assignment.role_name=edge.role_name
                    WHERE edge.tenant_id=$1 AND assignment.user_id=$2
                    UNION
                    SELECT edge.parent_role_name FROM iam_role_parents edge JOIN superiors ON edge.role_name=superiors.role_name WHERE edge.tenant_id=$1
                ), previous_recipients(role_name) AS (
                    SELECT unnest($3::text[])
                    UNION
                    SELECT edge.parent_role_name FROM iam_role_parents edge JOIN previous_recipients ON edge.role_name=previous_recipients.role_name WHERE edge.tenant_id=$1
                ), next_recipients(role_name) AS (
                    SELECT unnest($4::text[])
                    UNION
                    SELECT edge.parent_role_name FROM iam_role_parents edge JOIN next_recipients ON edge.role_name=next_recipients.role_name WHERE edge.tenant_id=$1
                ) SELECT EXISTS(SELECT FROM superiors JOIN previous_recipients USING(role_name) WHERE role_name NOT IN (SELECT role_name FROM next_recipients))
            "#).bind(tenant).bind(&previous.owner_id).bind(&old_roles).bind(&new_roles).fetch_one(&mut *tx).await?;
            ensure!(
                !revokes_superior,
                "Project permissions must preserve superior access"
            );
        }
        tx.commit().await?;
        let tuple = |relation: &str,
                     subject_type: &str,
                     subject_id: &str,
                     subject_relation: &str| AccessTuple {
            resource_type: "project".into(),
            resource_id: record.id.clone(),
            relation: relation.into(),
            subject_type: subject_type.into(),
            subject_id: subject_id.into(),
            subject_relation: subject_relation.into(),
        };
        let structural = [
            tuple("parent", "tenant", tenant, ""),
            tuple("owner", "user", &record.owner_id, ""),
        ];
        // Metadata and native projection share the IAM lifecycle lock. Every
        // read also checks current metadata, so a partial projection
        // fails closed.
        if previous.is_none() {
            access.set_many(tenant, &structural, true).await?;
        }
        let saved = self
            .save(tenant, Collection::Project, record, false, expected)
            .await?;
        if let Some(previous) = previous &&
            let Some(old) =
                previous.data.get("roles").and_then(Value::as_array)
        {
            for role in old.iter().filter_map(Value::as_str).filter(|role| {
                !roles.iter().any(|new| new.as_str() == Some(*role))
            }) {
                access
                    .set(
                        tenant,
                        &tuple("reader", "role", role, "member"),
                        false,
                    )
                    .await?;
            }
        }
        access.set_many(tenant, &structural, true).await?;
        for role in roles.iter().filter_map(Value::as_str) {
            access
                .set(tenant, &tuple("reader", "role", role, "member"), true)
                .await?;
        }
        lifecycle.release_now().await?;
        Ok(saved)
    }

    async fn expire_temporary(
        &self,
        tenant: &str,
        owner: &str,
        session: &str,
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let ids:Vec<(String,String)>=sqlx::query_as("UPDATE pengolo_ephemeral_records SET expires_at=$1 WHERE tenant_id=$2 AND owner_id=$3 AND ((kind='chat' AND id=$4) OR (kind IN ('generation','agent_state') AND data->>'chatId'=$4) OR (kind='file' AND data->>'temporarySession'=$4)) RETURNING kind,id").bind(now()).bind(tenant).bind(owner).bind(session).fetch_all(&mut *tx).await?;
        for (kind, id) in ids {
            sqlx::query("UPDATE pengolo_retention SET expires_at=$1 WHERE tenant_id=$2 AND kind=$3 AND id=$4 AND temporary").bind(now()).bind(tenant).bind(&kind).bind(&id).execute(&mut *tx).await?;
            if kind == "generation" {
                sqlx::query("DELETE FROM pengolo_capabilities WHERE tenant_id=$1 AND generation_id=$2 AND temporary").bind(tenant).bind(id).execute(&mut *tx).await?;
            }
        }
        tx.commit().await?;
        Ok(())
    }

    async fn list_scoped(
        &self,
        query: RecordQuery<'_>,
    ) -> Result<Vec<Record>> {
        let RecordQuery {
            upload_pin,
            tenant,
            collection,
            project,
            owner,
            search,
            after,
            limit,
        } = query;
        let mut tx = self.database.tenant(tenant).await?;
        let rows: Vec<Value> = sqlx::query_scalar(
            r"WITH visible AS NOT MATERIALIZED (
                SELECT * FROM pengolo_records
                 WHERE tenant_id=$1 AND kind=$2
                   AND (kind<>'project' OR data->>'deleted' IS DISTINCT FROM 'true')
                   AND (expires_at IS NULL OR expires_at>$3)
                   AND ((kind='agent' AND owner_id=$7) OR
                       (kind<>'agent' AND project_id IS NOT DISTINCT FROM $6
                         AND ($6::text IS NOT NULL OR owner_id=$7)))
                   AND (kind<>'file' OR
                       (data->>'status'='ready' AND data->>'uploadPolicy'=$9))
            )
            SELECT jsonb_build_object(
                'id',id,'ownerId',owner_id,'projectId',project_id,'expiresAt',expires_at,
                'revision',revision,'updatedAt',updated_at,
                'data',CASE WHEN kind='file' THEN data||jsonb_build_object('indexing',(
                    SELECT j.progress||jsonb_build_object('stage',CASE
                        WHEN j.lease IS NULL AND j.attempts>=8 THEN 'failed'
                        WHEN j.lease IS NULL AND j.attempts>0 THEN 'retrying'
                        ELSE j.progress->>'stage' END)
                    FROM retrieval_jobs j WHERE j.tenant_id=v.tenant_id AND j.source_id=v.id
                )) ELSE data END)
            FROM visible v
            WHERE ($4::text IS NULL OR (updated_at,id)<(
                SELECT updated_at,id FROM visible WHERE id=$4))
              AND ($8='' OR pengolo_filename_matches(data->>'name',$8))
            ORDER BY updated_at DESC,id DESC LIMIT $5",
        )
        .bind(tenant)
        .bind(collection.as_str())
        .bind(now())
        .bind(after)
        .bind(i64::try_from(limit.clamp(1,100))?)
        .bind(project)
        .bind(owner)
        .bind(search)
        .bind(upload_pin)
        .fetch_all(&mut *tx).await?;
        tx.commit().await?;
        rows.into_iter()
            .map(|row| {
                serde_json::from_value(row).context("Invalid workspace record")
            })
            .collect()
    }

    async fn generation_capability(
        &self,
        tenant: &str,
        id: &str,
    ) -> Result<Option<String>> {
        let mut tx = self.database.tenant(tenant).await?;
        let token = sqlx::query_scalar("SELECT token FROM pengolo_capabilities WHERE tenant_id=$1 AND generation_id=$2").bind(tenant).bind(id).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        Ok(token)
    }

    async fn get(
        &self,
        tenant: &str,
        collection: Collection,
        id: &str,
        temporary: bool,
    ) -> Result<Option<Record>> {
        let mut tx = self.database.tenant(tenant).await?;
        let record =
            Self::read(&mut tx, collection, id, temporary, false).await?;
        tx.commit().await?;
        Ok(record)
    }

    async fn list(
        &self,
        tenant: &str,
        collection: Collection,
        after: Option<&str>,
        limit: usize,
    ) -> Result<Vec<Record>> {
        let mut tx = self.database.tenant(tenant).await?;
        let rows: Vec<Value> = sqlx::query_scalar("SELECT jsonb_build_object('id',id,'ownerId',owner_id,'projectId',project_id,'expiresAt',expires_at,'revision',revision,'updatedAt',updated_at,'data',data) FROM pengolo_records WHERE tenant_id=$1 AND kind=$2 AND (kind<>'project' OR data->>'deleted' IS DISTINCT FROM 'true') AND (expires_at IS NULL OR expires_at>$3) AND ($4::text IS NULL OR (updated_at,id) < (SELECT updated_at,id FROM pengolo_records WHERE tenant_id=$1 AND kind=$2 AND id=$4)) ORDER BY updated_at DESC,id DESC LIMIT $5")
            .bind(tenant).bind(collection.as_str()).bind(now()).bind(after).bind(i64::try_from(limit.clamp(1,100))?).fetch_all(&mut *tx).await?;
        tx.commit().await?;
        rows.into_iter()
            .map(|row| {
                serde_json::from_value(row).context("Invalid workspace record")
            })
            .collect()
    }

    async fn save(
        &self,
        tenant: &str,
        collection: Collection,
        record: &Record,
        temporary: bool,
        expected: Option<i64>,
    ) -> Result<Record> {
        let mut tx = self.database.tenant(tenant).await?;
        if matches!(collection, Collection::Agent) {
            ensure!(!temporary, "Agent definitions cannot be ephemeral");
            sqlx::query(
                "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
            )
            .bind(format!("pengolo.agent:{tenant}:{}", record.owner_id))
            .execute(&mut *tx)
            .await?;
            if expected.is_none() {
                let count: i64 = sqlx::query_scalar("SELECT count(*) FROM pengolo_records WHERE tenant_id=$1 AND owner_id=$2 AND kind='agent'")
                    .bind(tenant).bind(&record.owner_id).fetch_one(&mut *tx).await?;
                ensure!(count < 64, "Agent limit reached");
            }
        }
        let updated_at = Self::write(
            &mut tx, tenant, collection, record, temporary, expected,
        )
        .await?;
        if matches!(collection, Collection::Chat) {
            sqlx::query(AssertSqlSafe(format!("UPDATE {} SET project_id=$1 WHERE tenant_id=$2 AND kind='generation' AND data->>'chatId'=$3 AND project_id IS DISTINCT FROM $1",table(temporary)))).bind(&record.project_id).bind(tenant).bind(&record.id).execute(&mut *tx).await?;
        }
        let saved = Record {
            revision: expected.unwrap_or(0) + 1,
            updated_at,
            ..record.clone()
        };
        tx.commit().await?;
        Ok(saved)
    }

    async fn remove(
        &self,
        tenant: &str,
        collection: Collection,
        id: &str,
        temporary: bool,
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        if matches!(collection, Collection::Chat) {
            let states: Vec<String> = sqlx::query_scalar(AssertSqlSafe(format!("DELETE FROM {} WHERE tenant_id=$1 AND kind='agent_state' AND data->>'chatId'=$2 RETURNING id", table(temporary)))).bind(tenant).bind(id).fetch_all(&mut *tx).await?;
            for state in states {
                sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND kind='agent_state' AND id=$2 AND temporary=$3").bind(tenant).bind(state).bind(temporary).execute(&mut *tx).await?;
            }
            let generations:Vec<String>=sqlx::query_scalar(AssertSqlSafe(format!("DELETE FROM {} WHERE tenant_id=$1 AND kind='generation' AND data->>'chatId'=$2 RETURNING id",table(temporary)))).bind(tenant).bind(id).fetch_all(&mut *tx).await?;
            for generation in generations {
                sqlx::query(AssertSqlSafe(format!(
                    "DELETE FROM {} WHERE tenant_id=$1 AND generation_id=$2",
                    output_table(temporary)
                )))
                .bind(tenant)
                .bind(&generation)
                .execute(&mut *tx)
                .await?;
                sqlx::query("DELETE FROM pengolo_capabilities WHERE tenant_id=$1 AND generation_id=$2").bind(tenant).bind(&generation).execute(&mut *tx).await?;
                sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND id=$2 AND kind IN ('generation','lease') AND temporary=$3").bind(tenant).bind(&generation).bind(temporary).execute(&mut *tx).await?;
            }
        }
        sqlx::query(AssertSqlSafe(format!(
            "DELETE FROM {} WHERE tenant_id=$1 AND kind=$2 AND id=$3",
            table(temporary)
        )))
        .bind(tenant)
        .bind(collection.as_str())
        .bind(id)
        .execute(&mut *tx)
        .await?;
        if matches!(collection, Collection::Generation) {
            sqlx::query(AssertSqlSafe(format!(
                "DELETE FROM {} WHERE tenant_id=$1 AND generation_id=$2",
                output_table(temporary)
            )))
            .bind(tenant)
            .bind(id)
            .execute(&mut *tx)
            .await?;
            sqlx::query("DELETE FROM pengolo_capabilities WHERE tenant_id=$1 AND generation_id=$2").bind(tenant).bind(id).execute(&mut *tx).await?;
            sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND kind='lease' AND id=$2").bind(tenant).bind(id).execute(&mut *tx).await?;
        }
        sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND kind=$2 AND id=$3 AND temporary=$4").bind(tenant).bind(collection.as_str()).bind(id).bind(temporary).execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(())
    }

    async fn reserve(
        &self,
        tenant: &str,
        actor: &str,
        input: &SendInput,
        capability: &str,
    ) -> Result<Reservation> {
        let id = uuid::Uuid::parse_str(&input.idempotency_key)?
            .simple()
            .to_string();
        let serialized = serde_json::to_value(input)?;
        let reservation_key = format!("{tenant}/{id}");

        let mut tx = self.database.tenant(tenant).await?;
        sqlx::query(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 59031))",
        )
        .bind(reservation_key)
        .execute(&mut *tx)
        .await?;
        if let Some(generation) = Self::read(
            &mut tx,
            Collection::Generation,
            &id,
            input.temporary,
            false,
        )
        .await?
        {
            ensure!(
                generation.owner_id == actor &&
                    generation.data.get("input") == Some(&serialized),
                "Idempotency key conflicts with an earlier request"
            );
            let chat_id = generation
                .data
                .get("chatId")
                .and_then(Value::as_str)
                .context("Invalid generation chat")?;
            let chat = Self::read(
                &mut tx,
                Collection::Chat,
                chat_id,
                input.temporary,
                false,
            )
            .await?
            .context("Conversation unavailable")?;
            tx.commit().await?;
            return Ok(Reservation {
                chat,
                generation,
                created: false,
            });
        }
        let expires_at = input.temporary.then(|| now() + TEMPORARY_TTL_MS);
        let existing = match &input.chat_id {
            Some(id) => {
                Self::read(
                    &mut tx,
                    Collection::Chat,
                    id,
                    input.temporary,
                    true,
                )
                .await?
            },
            None => None,
        };
        ensure!(
            input.chat_id.is_none() || input.temporary || existing.is_some(),
            "Conversation unavailable"
        );
        let (mut chat, expected) = match existing {
            Some(chat) => {
                let revision = chat.revision;
                (chat, Some(revision))
            },
            None => (
                Record {
                    id: input
                        .chat_id
                        .clone()
                        .filter(|_| input.temporary)
                        .unwrap_or_else(|| {
                            uuid::Uuid::new_v4().simple().to_string()
                        }),
                    owner_id: actor.into(),
                    project_id: input.project_id.clone(),
                    expires_at,
                    revision: 1,
                    updated_at: now(),
                    data: json!({"title":input.prompt.chars().take(80).collect::<String>(),"pinned":false,"messages":[],"activeGeneration":null}),
                },
                None,
            ),
        };
        ensure!(
            chat.project_id == input.project_id,
            "Conversation project changed"
        );
        ensure!(
            chat.data.get("activeGeneration").is_none_or(Value::is_null),
            "A generation is already active"
        );
        let data =
            chat.data.as_object_mut().context("Invalid conversation")?;
        ensure!(
            data.get("pluginGeneration").is_none(),
            "Plugin conversations cannot be replayed"
        );
        if input.plugin_context.is_some() {
            data.insert("pluginGeneration".into(), json!(id));
        }
        data.insert("activeGeneration".into(), json!(id));
        data.insert("generationContext".into(), json!({"graphContext":input.graph_context,"modelAlias":input.model_alias,"webSearch":input.web_search || input.web_query.is_some(),"agentIds":input.agent_ids}));
        let messages = data
            .get_mut("messages")
            .and_then(Value::as_array_mut)
            .context("Invalid conversation messages")?;
        ensure!(messages.len() < 1000, "Conversation message limit reached");
        messages.push(json!({"id":id,"role":"user","text":input.prompt,"fileIds":input.file_ids,"generationId":id,"status":"pending"}));
        chat.updated_at = Self::write(
            &mut tx,
            tenant,
            Collection::Chat,
            &chat,
            input.temporary,
            expected,
        )
        .await?;
        chat.revision = expected
            .unwrap_or(0)
            .checked_add(1)
            .context("Conversation revision overflow")?;
        let generation = Record {
            id: id.clone(),
            owner_id: actor.into(),
            project_id: chat.project_id.clone(),
            expires_at: chat.expires_at,
            revision: 1,
            updated_at: now(),
            data: Value::Object(
                [
                    ("chatId".into(), Value::String(chat.id.clone())),
                    ("input".into(), serialized),
                    ("status".into(), Value::from("pending")),
                    ("sequence".into(), Value::from(0)),
                    ("response".into(), Value::String(String::new())),
                    ("evidence".into(), Value::Array(Vec::new())),
                    ("leaseExpires".into(), Value::from(now() + 45000)),
                ]
                .into_iter()
                .collect(),
            ),
        };
        Self::write(
            &mut tx,
            tenant,
            Collection::Generation,
            &generation,
            input.temporary,
            None,
        )
        .await?;
        sqlx::query("INSERT INTO pengolo_capabilities(tenant_id,token,generation_id,temporary,expires_at) VALUES($1,$2,$3,$4,$5)").bind(tenant).bind(capability).bind(&id).bind(input.temporary).bind(now()+86_400_000).execute(&mut *tx).await?;
        sqlx::query("INSERT INTO pengolo_retention(tenant_id,kind,id,temporary,expires_at) VALUES($1,'lease',$2,$3,$4)").bind(tenant).bind(&id).bind(input.temporary).bind(now()+45000).execute(&mut *tx).await?;
        ensure!(
            chat.expires_at.is_none_or(|deadline| deadline > now()),
            "Conversation unavailable"
        );
        tx.commit().await?;
        Ok(Reservation {
            chat,
            generation,
            created: true,
        })
    }

    async fn append(
        &self,
        tenant: &str,
        id: &str,
        temporary: bool,
        event: &OutputEvent,
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let mut generation =
            Self::read(&mut tx, Collection::Generation, id, temporary, true)
                .await?
                .context("Generation unavailable")?;
        let sequence = generation
            .data
            .get("sequence")
            .and_then(Value::as_i64)
            .context("Invalid generation cursor")?;
        if event.sequence == -2 &&
            generation
                .data
                .get("leaseExpires")
                .and_then(Value::as_i64)
                .is_some_and(|deadline| deadline > now())
        {
            tx.commit().await?;
            return Ok(());
        }
        let event_sequence = if event.sequence < 0 {
            ensure!(
                matches!(event.kind.as_str(), "failed" | "cancelled"),
                "Invalid terminal command"
            );
            i32::try_from(sequence + 1)?
        } else {
            event.sequence
        };
        if event_sequence > 0 && i64::from(event_sequence) <= sequence {
            let stored: Option<(String,String)> = sqlx::query_as(AssertSqlSafe(format!("SELECT kind,content FROM {} WHERE tenant_id=$1 AND generation_id=$2 AND sequence=$3", output_table(temporary)))).bind(tenant).bind(id).bind(event_sequence).fetch_optional(&mut *tx).await?;
            ensure!(
                stored
                    .as_ref()
                    .is_some_and(|(kind, content)| kind == &event.kind &&
                        content == &event.content),
                "Output replay conflict"
            );
            tx.commit().await?;
            return Ok(());
        }
        ensure!(
            matches!(
                generation.data.get("status").and_then(Value::as_str),
                Some("pending" | "running")
            ),
            "Generation is terminal"
        );
        ensure!(event.content.len() <= 65536, "Output batch exceeds limit");
        let revision = generation.revision;
        let data = generation
            .data
            .as_object_mut()
            .context("Invalid generation")?;
        data.insert("leaseExpires".into(), json!(now() + 45000));
        if event.kind != "heartbeat" {
            ensure!(
                i64::from(event_sequence) == sequence + 1,
                "Output cursor gap"
            );
            ensure!(
                matches!(
                    event.kind.as_str(),
                    "content" |
                        "tool" |
                        "activity" |
                        "completed" |
                        "failed" |
                        "cancelled"
                ),
                "Invalid output event"
            );
            data.insert("sequence".into(), json!(event_sequence));
            if event.kind == "tool" {
                event.validate_tool_progress()?;
                let offset = data
                    .get("response")
                    .and_then(Value::as_str)
                    .context("Missing generation output")?
                    .encode_utf16()
                    .count();
                let checkpoints = data
                    .entry("toolCheckpoints")
                    .or_insert_with(|| json!([]))
                    .as_array_mut()
                    .context("Invalid tool checkpoints")?;
                if checkpoints.len() < 32 {
                    checkpoints.push(
                        json!({"offset":offset,"operation":event.content}),
                    );
                }
            }
            if event.kind == "activity" {
                let activity =
                    crate::domain::agent_activity::AgentActivity::parse_live(
                        &event.content,
                    )?;
                use crate::domain::agent_activity::AgentActivity;

                let kind = match activity {
                    AgentActivity::WebResearch { .. } => Some("web_research"),
                    AgentActivity::Warning { .. } => Some("warning"),
                    AgentActivity::Python { .. } => Some("python"),
                    AgentActivity::Question { .. } => Some("question"),
                    _ => None,
                };
                if let Some(kind) = kind {
                    let kinds = data
                        .entry("activityKinds")
                        .or_insert_with(|| json!([]))
                        .as_array_mut()
                        .context("Invalid activity kinds")?;
                    if !kinds.iter().any(|value| value.as_str() == Some(kind))
                    {
                        kinds.push(json!(kind));
                    }
                }
            }
            if event.kind == "content" {
                let response = data
                    .get_mut("response")
                    .context("Missing generation output")?;
                let Value::String(text) = response else {
                    anyhow::bail!("Invalid generation output");
                };
                ensure!(
                    text.len() + event.content.len() <= 1048576,
                    "Output exceeds limit"
                );
                text.push_str(&event.content);
            }
            sqlx::query(AssertSqlSafe(format!("INSERT INTO {}(tenant_id,generation_id,sequence,kind,content) VALUES($1,$2,$3,$4,$5)", output_table(temporary)))).bind(tenant).bind(id).bind(event_sequence).bind(&event.kind).bind(&event.content).execute(&mut *tx).await?;
        }
        let terminal = matches!(
            event.kind.as_str(),
            "completed" | "failed" | "cancelled"
        );
        data.insert(
            "status".into(),
            json!(if terminal {
                event.kind.as_str()
            } else {
                "running"
            }),
        );
        if terminal {
            let chat_id = data
                .get("chatId")
                .and_then(Value::as_str)
                .context("Invalid generation chat")?;
            if let Some(mut chat) =
                Self::read(&mut tx, Collection::Chat, chat_id, temporary, true)
                    .await?
            {
                let chat_revision = chat.revision;
                let chat_data =
                    chat.data.as_object_mut().context("Invalid chat")?;
                chat_data.insert("activeGeneration".into(), Value::Null);
                let messages = chat_data
                    .get_mut("messages")
                    .and_then(Value::as_array_mut)
                    .context("Invalid messages")?;
                if let Some(message) = messages.iter_mut().find(|message| {
                    message.get("id").and_then(Value::as_str) == Some(id)
                }) && let Some(message) = message.as_object_mut()
                {
                    message.insert("status".into(), json!(event.kind));
                }
                let mut message = json!({
                    "id": uuid::Uuid::new_v4().simple().to_string(),
                    "role": "assistant",
                    "text": data.get("response"),
                    "generationId": id,
                    "status": event.kind,
                    "evidence": data.get("evidence"),
                    "fileIds": data.get("artifactIds").cloned().unwrap_or_else(|| json!([])),
                    "activityKinds": data.get("activityKinds").cloned().unwrap_or_else(|| json!([])),
                    "toolCheckpoints": data.get("toolCheckpoints").cloned().unwrap_or_else(|| json!([]))
                });
                crate::adapters::legacy_drafts::carry_forward(
                    data,
                    message
                        .as_object_mut()
                        .context("Invalid assistant message")?,
                );
                messages.push(message);
                Self::write(
                    &mut tx,
                    tenant,
                    Collection::Chat,
                    &chat,
                    temporary,
                    Some(chat_revision),
                )
                .await?;
            }
            sqlx::query("DELETE FROM pengolo_capabilities WHERE tenant_id=$1 AND generation_id=$2").bind(tenant).bind(id).execute(&mut *tx).await?;
            sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id=$1 AND kind='lease' AND id=$2").bind(tenant).bind(id).execute(&mut *tx).await?;
        } else {
            sqlx::query("UPDATE pengolo_retention SET expires_at=$1 WHERE tenant_id=$2 AND kind='lease' AND id=$3 AND temporary=$4").bind(now()+45000).bind(tenant).bind(id).bind(temporary).execute(&mut *tx).await?;
        }
        Self::write(
            &mut tx,
            tenant,
            Collection::Generation,
            &generation,
            temporary,
            Some(revision),
        )
        .await?;
        tx.commit().await?;
        Ok(())
    }

    async fn events(
        &self,
        tenant: &str,
        generation: &str,
        temporary: bool,
        after: i32,
    ) -> Result<Vec<OutputEvent>> {
        let mut tx = self.database.tenant(tenant).await?;
        let table = output_table(temporary);
        let rows: Vec<(i32, String, String)> = sqlx::query_as(AssertSqlSafe(
            format!(
                "SELECT sequence,kind,content FROM {table}
             WHERE tenant_id=$1 AND generation_id=$2 AND sequence>$3
             ORDER BY sequence LIMIT $4"
            ),
        ))
        .bind(tenant)
        .bind(generation)
        .bind(after.max(0))
        .bind(i64::from(
            crate::application::ports::pengolo_store::OUTPUT_REPLAY_PAGE_SIZE,
        ))
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows
            .into_iter()
            .map(|(sequence, kind, content)| OutputEvent {
                sequence,
                kind,
                content,
            })
            .collect())
    }

    async fn resolve_capability(
        &self,
        capability: &str,
    ) -> Result<(String, Record, bool)> {
        let (tenant, id, temporary) =
            self.database.pengolo_capability(capability).await?;
        let record = self
            .get(&tenant, Collection::Generation, &id, temporary)
            .await?
            .context("Generation unavailable")?;
        ensure!(
            matches!(
                record.data.get("status").and_then(Value::as_str),
                Some("pending" | "running")
            ),
            "Generation is terminal"
        );
        Ok((tenant, record, temporary))
    }

    async fn record_generated_file(
        &self,
        tenant: &str,
        id: &str,
        temporary: bool,
        file_id: &str,
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let mut generation =
            Self::read(&mut tx, Collection::Generation, id, temporary, true)
                .await?
                .context("Generation unavailable")?;
        ensure!(
            matches!(
                generation.data.get("status").and_then(Value::as_str),
                Some("pending" | "running")
            ),
            "Generation is no longer active"
        );
        let file =
            Self::read(&mut tx, Collection::File, file_id, temporary, false)
                .await?
                .context("Generated file unavailable")?;
        ensure!(
            file.owner_id == generation.owner_id &&
                file.project_id == generation.project_id &&
                file.data.get("status").and_then(Value::as_str) ==
                    Some("ready") &&
                file.data
                    .get("compilationJob")
                    .and_then(Value::as_str)
                    .is_some(),
            "Generated file scope changed"
        );
        let revision = generation.revision;
        let artifacts = generation
            .data
            .as_object_mut()
            .context("Invalid generation")?
            .entry("artifactIds")
            .or_insert_with(|| json!([]))
            .as_array_mut()
            .context("Invalid generated attachments")?;
        let value = json!(file_id);
        if !artifacts.contains(&value) {
            ensure!(
                artifacts.len() < 64,
                "Generated attachment limit reached"
            );
            artifacts.push(value);
            Self::write(
                &mut tx,
                tenant,
                Collection::Generation,
                &generation,
                temporary,
                Some(revision),
            )
            .await?;
        }
        tx.commit().await?;
        tracing::info!(
            event.name = "pengolo.generated_attachment.linked",
            temporary
        );
        Ok(())
    }

    async fn record_evidence(
        &self,
        tenant: &str,
        id: &str,
        temporary: bool,
        sources: &[EvidenceSource],
    ) -> Result<()> {
        let mut tx = self.database.tenant(tenant).await?;
        let mut generation =
            Self::read(&mut tx, Collection::Generation, id, temporary, true)
                .await?
                .context("Generation unavailable")?;
        let revision = generation.revision;
        let evidence = generation
            .data
            .get_mut("evidence")
            .and_then(Value::as_array_mut)
            .context("Invalid evidence")?;
        for source in sources {
            let value = serde_json::to_value(source)?;
            if !evidence.contains(&value) {
                ensure!(evidence.len() < 512, "Evidence limit reached");
                evidence.push(value);
            }
        }
        Self::write(
            &mut tx,
            tenant,
            Collection::Generation,
            &generation,
            temporary,
            Some(revision),
        )
        .await?;
        tx.commit().await?;
        Ok(())
    }

    async fn expire_leases(&self, tenant: &str) -> Result<()> {
        for temporary in [false, true] {
            let mut tx = self.database.tenant(tenant).await?;
            let query = format!(
                r#"
                SELECT id
                FROM {}
                WHERE tenant_id = $1 AND kind = 'generation'
                  AND data->>'status' IN ('pending', 'running')
                  AND (data->>'leaseExpires')::bigint < $2
                ORDER BY (data->>'leaseExpires')::bigint, id
                LIMIT 100
                "#,
                table(temporary)
            );
            let ids: Vec<String> = sqlx::query_scalar(AssertSqlSafe(query))
                .bind(tenant)
                .bind(now())
                .fetch_all(&mut *tx)
                .await?;
            tx.commit().await?;
            for id in ids {
                if self
                    .get(tenant, Collection::Generation, &id, temporary)
                    .await?
                    .is_some()
                {
                    let sequence = -2;
                    if let Err(_error) = self
                        .append(
                            tenant,
                            &id,
                            temporary,
                            &OutputEvent {
                                sequence,
                                kind: "failed".into(),
                                content: String::new(),
                            },
                        )
                        .await
                    {
                        tracing::warn!(
                            event.name = "pengolo.lease_expiry_race"
                        );
                    }
                }
            }
        }
        Ok(())
    }

    async fn expired_objects(
        &self,
        tenant: &str,
    ) -> Result<Vec<ObjectExpiry>> {
        let mut tx = self.database.tenant(tenant).await?;
        let rows: Vec<(String, String, bool)> = sqlx::query_as(
            r#"
            SELECT kind, id, temporary
            FROM pengolo_retention
            WHERE tenant_id = $1 AND kind IN ('file', 'staging')
              AND expires_at <= $2
            ORDER BY expires_at, kind, id, temporary
            LIMIT 100
            "#,
        )
        .bind(tenant)
        .bind(now())
        .fetch_all(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(rows
            .into_iter()
            .map(|(kind, id, temporary)| ObjectExpiry {
                id,
                staging: kind == "staging",
                temporary,
            })
            .collect())
    }

    async fn cleanup_tenants(&self) -> Result<Vec<String>> {
        self.database.pengolo_cleanup_tenants().await
    }

    async fn expired(
        &self,
        tenant: &str,
    ) -> Result<Vec<(Collection, Record, bool)>> {
        let mut result = Vec::new();
        for temporary in [false, true] {
            let mut tx = self.database.tenant(tenant).await?;
            let query = format!(
                r#"
                SELECT kind, jsonb_build_object(
                    'id', id, 'ownerId', owner_id, 'projectId', project_id,
                    'expiresAt', expires_at, 'revision', revision, 'updatedAt', updated_at,
                    'data', data
                )
                FROM {}
                WHERE tenant_id = $1 AND expires_at <= $2
                  AND kind IN ('file', 'chat', 'generation', 'agent_state')
                ORDER BY expires_at, kind, id
                LIMIT 100
                "#,
                table(temporary)
            );
            let rows: Vec<(String, Value)> =
                sqlx::query_as(AssertSqlSafe(query))
                    .bind(tenant)
                    .bind(now())
                    .fetch_all(&mut *tx)
                    .await?;
            tx.commit().await?;
            for (kind, value) in rows {
                let collection = match kind.as_str() {
                    "file" => Collection::File,
                    "chat" => Collection::Chat,
                    "generation" => Collection::Generation,
                    "agent_state" => Collection::AgentState,
                    _ => continue,
                };
                result.push((
                    collection,
                    serde_json::from_value(value)?,
                    temporary,
                ));
            }
        }
        Ok(result)
    }
}

#[cfg(test)]
struct EmptyAccess;
#[cfg(test)]
#[async_trait::async_trait]
impl crate::application::ports::access_store::AccessStore for EmptyAccess {
    async fn tuples(
        &self,
        _: &str,
        _: usize,
    ) -> Result<Vec<crate::application::ports::access_store::AccessTuple>>
    {
        Ok(Vec::new())
    }

    async fn set(
        &self,
        _: &str,
        _: &crate::application::ports::access_store::AccessTuple,
        _: bool,
    ) -> Result<()> {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::ImageExt;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;

    use super::*;
    use crate::domain::pengolo::SendInput;

    #[tokio::test]
    async fn generated_attachments_survive_deletion_without_becoming_input_evidence()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let store = PgPengoloStore::new(database);
        let chat = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: now(),
            data: json!({"messages":[],"activeGeneration":"b".repeat(32)}),
        };
        store
            .save("tenant_a", Collection::Chat, &chat, false, None)
            .await?;
        let generation = Record {
            id: "b".repeat(32),
            data: json!({"chatId":chat.id,"status":"running","sequence":0,"response":"","evidence":[]}),
            ..chat.clone()
        };
        store
            .save("tenant_a", Collection::Generation, &generation, false, None)
            .await?;
        let file = Record {
            id: "c".repeat(32),
            expires_at: Some(now() + 60000),
            data: json!({"status":"ready","compilationJob":"d".repeat(32),"key":"tenant_a/alice/demo.pdf"}),
            ..chat.clone()
        };
        store
            .save("tenant_a", Collection::File, &file, false, None)
            .await?;
        let (first, second) = tokio::join!(
            store.record_generated_file(
                "tenant_a",
                &generation.id,
                false,
                &file.id
            ),
            store.record_generated_file(
                "tenant_a",
                &generation.id,
                false,
                &file.id
            )
        );
        first?;
        second?;
        assert!(
            store
                .record_generated_file(
                    "tenant_b",
                    &generation.id,
                    false,
                    &file.id
                )
                .await
                .is_err()
        );
        let foreign = Record {
            id: "e".repeat(32),
            owner_id: "bob".into(),
            ..file.clone()
        };
        store
            .save("tenant_a", Collection::File, &foreign, false, None)
            .await?;
        assert!(
            store
                .record_generated_file(
                    "tenant_a",
                    &generation.id,
                    false,
                    &foreign.id
                )
                .await
                .is_err()
        );
        store
            .remove("tenant_a", Collection::File, &file.id, false)
            .await?;
        store
            .append(
                "tenant_a",
                &generation.id,
                false,
                &OutputEvent {
                    sequence: 1,
                    kind: "content".into(),
                    content: "See the generated document.".into(),
                },
            )
            .await?;
        store
            .append(
                "tenant_a",
                &generation.id,
                false,
                &OutputEvent {
                    sequence: 2,
                    kind: "completed".into(),
                    content: String::new(),
                },
            )
            .await?;
        let saved = store
            .get("tenant_a", Collection::Chat, &chat.id, false)
            .await?
            .context("Missing chat")?;
        let answer = saved
            .data
            .get("messages")
            .and_then(Value::as_array)
            .and_then(|items| items.last())
            .context("Missing answer")?;
        assert_eq!(
            answer.get("text"),
            Some(&json!("See the generated document."))
        );
        assert_eq!(answer.get("fileIds"), Some(&json!([file.id])));
        assert_eq!(answer.get("evidence"), Some(&json!([])));
        assert!(
            store
                .record_generated_file(
                    "tenant_a",
                    &generation.id,
                    false,
                    &foreign.id
                )
                .await
                .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn generated_file_reservation_is_atomic_idempotent_and_payload_bound()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let store = PgPengoloStore::new(database);
        let record = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: Some(now() + 60_000),
            revision: 1,
            updated_at: now(),
            data: json!({"name":"report.pdf","originalName":"report.pdf","mime":"application/pdf","size":100,"checksum":"sha","key":"tenant_a/alice/pengolo/id.pdf","stagingKey":"tenant_a/alice/pengolo/id","stagingExpiresAt":now()+60_000,"status":"uploading","temporarySession":null}),
        };
        let (first, second) = tokio::join!(
            store.reserve_file("tenant_a", &record, false),
            store.reserve_file("tenant_a", &record, false)
        );
        let first = first?;
        let second = second?;
        assert_eq!(first.data, second.data);
        let mut conflicting = record.clone();
        *conflicting
            .data
            .get_mut("checksum")
            .context("Missing fixture checksum")? = json!("changed");
        assert!(
            store
                .reserve_file("tenant_a", &conflicting, false)
                .await
                .is_err()
        );
        let mut other = record;
        other.owner_id = "bob".into();
        assert!(store.reserve_file("tenant_a", &other, false).await.is_err());
        Ok(())
    }

    #[tokio::test]
    async fn agent_checkpoints_are_tenant_scoped_revisioned_and_expiring()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let store = PgPengoloStore::new(database);
        for temporary in [false, true] {
            let checkpoint = Record {
                id: "d".repeat(32),
                owner_id: "alice".into(),
                project_id: None,
                expires_at: Some(now() + 60000),
                revision: 1,
                updated_at: now(),
                data: json!({
                    "key": "native:task:qualification",
                    "value": "x".repeat(1_572_864 - 2)
                }),
            };
            let mut oversized = checkpoint.clone();
            oversized.data = json!({"value": "x".repeat(2_097_152)});
            assert!(
                store
                    .save(
                        "tenant_a",
                        Collection::AgentState,
                        &oversized,
                        temporary,
                        None
                    )
                    .await
                    .is_err()
            );
            let saved = store
                .save(
                    "tenant_a",
                    Collection::AgentState,
                    &checkpoint,
                    temporary,
                    None,
                )
                .await?;
            assert!(
                store
                    .get(
                        "tenant_b",
                        Collection::AgentState,
                        &saved.id,
                        temporary
                    )
                    .await?
                    .is_none()
            );
            assert!(
                store
                    .save(
                        "tenant_a",
                        Collection::AgentState,
                        &saved,
                        temporary,
                        Some(0)
                    )
                    .await
                    .is_err()
            );
            let restored = store
                .get("tenant_a", Collection::AgentState, &saved.id, temporary)
                .await?
                .context("Checkpoint lost")?;
            assert_eq!(restored.data, checkpoint.data);
            assert_eq!(restored.expires_at, checkpoint.expires_at);
        }
        Ok(())
    }

    #[tokio::test]
    async fn handwritten_marks_are_private_even_after_pool_reuse() -> Result<()>
    {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{}:{}/postgres",
                container.get_host().await?,
                container.get_host_port_ipv4(5432).await?
            ),
            1,
        )
        .await?;
        database.verify_security().await?;
        let store = PgPengoloStore::new(database.clone());
        let id = "a".repeat(32);
        let sealed = vec![42; 40];
        store
            .create_signature("tenant_a", "alice", &id, "Initials", &sealed)
            .await?;
        assert!(
            store
                .update_signature_caption("tenant_a", "alice", &id, true)
                .await?
        );
        assert!(
            store
                .signatures("tenant_a", "alice")
                .await?
                .iter()
                .any(|mark| mark.include_caption)
        );
        assert_eq!(
            store.signature_trace("tenant_a", "alice", &id).await?,
            Some(sealed)
        );
        for (tenant, owner) in [("tenant_a", "bob"), ("tenant_b", "alice")] {
            assert!(store.signatures(tenant, owner).await?.is_empty());
            assert_eq!(store.signature_trace(tenant, owner, &id).await?, None);
            assert!(
                !store
                    .update_signature_caption(tenant, owner, &id, false)
                    .await?
            );
            assert!(!store.delete_signature(tenant, owner, &id).await?);
        }
        let visible: i64 =
            sqlx::query_scalar("SELECT count(*) FROM pengolo_signatures")
                .fetch_one(database.system())
                .await?;
        assert_eq!(visible, 0);
        assert!(
            store
                .create_signing_vault("tenant_a", "alice", "first")
                .await?
        );
        assert!(
            !store
                .create_signing_vault("tenant_a", "alice", "replacement")
                .await?
        );
        assert_eq!(
            store.signing_vault("tenant_a", "alice").await?.as_deref(),
            Some("first")
        );
        assert!(store.signing_vault("tenant_b", "alice").await?.is_none());
        assert!(store.signing_vault("tenant_a", "bob").await?.is_none());
        assert!(store.delete_signature("tenant_a", "alice", &id).await?);
        assert!(!store.delete_signature("tenant_a", "alice", &id).await?);
        assert!(store.signatures("tenant_a", "alice").await?.is_empty());
        Ok(())
    }

    #[tokio::test]
    async fn preferences_remain_owner_scoped_revisioned_and_unique()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let store = PgPengoloStore::new(database);
        let record = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 0,
            data: json!({"instructions":"Use a formal tone."}),
        };
        let saved = store
            .save("tenant_a", Collection::Preference, &record, false, None)
            .await?;
        for (tenant, owner, count) in [
            ("tenant_a", "alice", 1),
            ("tenant_a", "bob", 0),
            ("tenant_b", "alice", 0),
        ] {
            let rows = store
                .list_scoped(RecordQuery {
                    tenant,
                    collection: Collection::Preference,
                    upload_pin: None,
                    project: None,
                    owner,
                    search: "",
                    after: None,
                    limit: 1,
                })
                .await?;
            assert_eq!(rows.len(), count);
        }
        let mut duplicate = record.clone();
        duplicate.id = "b".repeat(32);
        assert!(
            store
                .save(
                    "tenant_a",
                    Collection::Preference,
                    &duplicate,
                    false,
                    None
                )
                .await
                .is_err()
        );
        assert!(
            store
                .save("tenant_a", Collection::Preference, &record, true, None)
                .await
                .is_err()
        );
        let revised = store
            .save(
                "tenant_a",
                Collection::Preference,
                &record,
                false,
                Some(saved.revision),
            )
            .await?;
        assert_eq!(revised.revision, 2);
        assert!(
            store
                .save(
                    "tenant_a",
                    Collection::Preference,
                    &record,
                    false,
                    Some(saved.revision)
                )
                .await
                .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn file_deletion_preserves_live_metadata_after_index_revision_changes()
    -> Result<()> {
        use crate::adapters::outbound::database::document_index::PgDocumentIndex;
        use crate::application::ports::document_index::{
            DocumentIndex, IndexScope,
        };
        use crate::domain::document_retrieval::{SearchInput, Unit};

        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let index = PgDocumentIndex::new(database.clone());
        let store = PgPengoloStore::new(database);
        let objects = DelayedObjects::default();
        for temporary in [false, true] {
            let file = Record {
                id: "a".repeat(32),
                owner_id: "alice".into(),
                project_id: None,
                expires_at: Some(now() + 60000),
                revision: 1,
                updated_at: 0,
                data: json!({"uploadPolicy":"contract","status":"ready","name":"proof.pdf","mime":"application/pdf","key":"tenant_a/alice/proof.pdf","checksum":"checksum","stagingKey":"staged","temporarySession":if temporary {Some("session")} else {None}}),
            };
            let snapshot = store
                .save("tenant_a", Collection::File, &file, temporary, None)
                .await?;
            let mut enriched = snapshot.clone();
            enriched
                .data
                .as_object_mut()
                .context("Invalid fixture")?
                .insert(
                    "retrieval".into(),
                    json!({"status":"ready","revision":"published"}),
                );
            enriched
                .data
                .as_object_mut()
                .context("Invalid fixture")?
                .remove("stagingKey");
            let mut enriched = store
                .save(
                    "tenant_a",
                    Collection::File,
                    &enriched,
                    temporary,
                    Some(snapshot.revision),
                )
                .await?;
            assert!(
                store
                    .save(
                        "tenant_a",
                        Collection::File,
                        &snapshot,
                        temporary,
                        Some(snapshot.revision)
                    )
                    .await
                    .is_err()
            );
            assert!(
                store
                    .expire_file("tenant_b", &snapshot, temporary)
                    .await
                    .is_err()
            );
            let mut wrong_scope = snapshot.clone();
            wrong_scope.owner_id = "bob".into();
            assert!(
                store
                    .expire_file("tenant_a", &wrong_scope, temporary)
                    .await
                    .is_err()
            );
            let mut wrong_scope = snapshot.clone();
            wrong_scope.project_id = Some("other".into());
            assert!(
                store
                    .expire_file("tenant_a", &wrong_scope, temporary)
                    .await
                    .is_err()
            );
            for field in ["key", "checksum", "temporarySession"] {
                let mut wrong_scope = snapshot.clone();
                wrong_scope
                    .data
                    .as_object_mut()
                    .context("Invalid fixture")?
                    .insert(field.into(), json!("other"));
                assert!(
                    store
                        .expire_file("tenant_a", &wrong_scope, temporary)
                        .await
                        .is_err()
                );
            }
            let input =
                SearchInput::parse(json!({"query":"proof","mode":"lexical"}))?;
            let scope = || IndexScope {
                upload_pin: "contract",
                tenant: "tenant_a",
                owner: "alice",
                input: &input,
            };
            let indexing = if temporary {
                None
            } else {
                index.enqueue("tenant_a", &snapshot.id).await?;
                let job = index
                    .claim("tenant_a")
                    .await?
                    .context("Missing indexing job")?;
                index
                    .stage(
                        "tenant_a",
                        &job,
                        &[Unit {
                            id: "b".repeat(64),
                            ordinal: 0,
                            text: "proof".into(),
                            start: 0,
                            end: 5,
                            page: Some(1),
                            facts: Vec::new(),
                        }],
                        &[],
                        None,
                    )
                    .await?;
                index
                    .checkpoint(
                        "tenant_a",
                        &job,
                        &["enrichment_pending".into()],
                    )
                    .await?;
                enriched = store
                    .get("tenant_a", Collection::File, &snapshot.id, false)
                    .await?
                    .context("Missing indexed file")?;
                assert_eq!(
                    index.candidates(scope(), None, None).await?.hits.len(),
                    1
                );
                Some(job)
            };
            store.expire_file("tenant_a", &snapshot, temporary).await?;
            if let Some(job) = indexing {
                assert!(index.renew("tenant_a", &job).await.is_err());
                assert!(
                    index.checkpoint("tenant_a", &job, &[]).await.is_err()
                );
                assert!(
                    index
                        .candidates(scope(), None, None)
                        .await?
                        .hits
                        .is_empty()
                );
            }
            assert!(
                store
                    .get("tenant_a", Collection::File, &snapshot.id, temporary)
                    .await?
                    .is_none()
            );
            assert!(
                store
                    .refresh_file_retention("tenant_a", &enriched, temporary)
                    .await
                    .is_err()
            );
            let mut tx = store.database.tenant("tenant_a").await?;
            let (data, revision, expiry): (Value, i64, i64) = sqlx::query_as(AssertSqlSafe(format!("SELECT data,revision,expires_at FROM {} WHERE tenant_id=$1 AND kind='file' AND id=$2", table(temporary)))).bind("tenant_a").bind(&snapshot.id).fetch_one(&mut *tx).await?;
            let deadline: i64 = sqlx::query_scalar("SELECT expires_at FROM pengolo_retention WHERE tenant_id=$1 AND kind='file' AND id=$2 AND temporary=$3").bind("tenant_a").bind(&snapshot.id).bind(temporary).fetch_one(&mut *tx).await?;
            tx.commit().await?;
            assert_eq!(data.get("status"), Some(&json!("deleted")));
            assert_eq!(data.get("retrieval"), enriched.data.get("retrieval"));
            assert!(data.get("stagingKey").is_none());
            assert_eq!(revision, enriched.revision + 1);
            assert_eq!(deadline, expiry);
            assert!(expiry <= now());
            assert!(
                store
                    .purge_file(
                        "tenant_a",
                        &snapshot.id,
                        temporary,
                        false,
                        &objects
                    )
                    .await?
            );
            if !temporary {
                let mut tx = store.database.tenant("tenant_a").await?;
                let remaining: (i64, i64) = sqlx::query_as("SELECT (SELECT count(*) FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2),(SELECT count(*) FROM retrieval_units WHERE tenant_id=$1 AND source_id=$2)")
                    .bind("tenant_a").bind(&snapshot.id).fetch_one(&mut *tx).await?;
                tx.commit().await?;
                assert_eq!(remaining, (0, 0));
            }
        }
        assert_eq!(
            objects.deletions.load(std::sync::atomic::Ordering::SeqCst),
            2
        );
        Ok(())
    }

    #[tokio::test]
    async fn authorized_file_reads_renew_retention_without_reviving_expired_files()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let store = std::sync::Arc::new(PgPengoloStore::new(database));
        let file = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: Some(now() + 60000),
            revision: 1,
            updated_at: 0,
            data: json!({"status":"ready","key":"tenant_a/alice/proof.pdf"}),
        };
        let file = store
            .save("tenant_a", Collection::File, &file, false, None)
            .await?;
        let mut tx = store.database.tenant("tenant_a").await?;
        let deadline = now() - 1;
        sqlx::query("UPDATE pengolo_retention SET expires_at=$1 WHERE tenant_id=$2 AND kind='file' AND id=$3").bind(deadline).bind("tenant_a").bind(&file.id).execute(&mut *tx).await?;
        sqlx::query("INSERT INTO pengolo_retention(tenant_id,kind,id,temporary,expires_at) VALUES ('tenant_a','staging','fixture',true,$1),('tenant_a','staging','fixture',false,$1)")
            .bind(deadline).execute(&mut *tx).await?;
        tx.commit().await?;
        let stale_cleanup = store.expired_objects("tenant_a").await?;
        assert_eq!(
            stale_cleanup
                .iter()
                .map(|expiry| (
                    expiry.id.as_str(),
                    expiry.staging,
                    expiry.temporary
                ))
                .collect::<Vec<_>>(),
            [
                (file.id.as_str(), false, false),
                ("fixture", true, false),
                ("fixture", true, true)
            ]
        );
        let mut tx = store.database.tenant("tenant_a").await?;
        sqlx::query("DELETE FROM pengolo_retention WHERE tenant_id='tenant_a' AND kind='staging' AND id='fixture'")
            .execute(&mut *tx).await?;
        sqlx::query(r#"
            INSERT INTO pengolo_records (tenant_id, kind, id, owner_id, expires_at, updated_at, data)
            VALUES ('tenant_a','file',repeat('c',32),'alice',2,0,'{}'),
                   ('tenant_a','file',repeat('b',32),'alice',2,0,'{}'),
                   ('tenant_a','file',repeat('d',32),'alice',1,0,'{}')
        "#).execute(&mut *tx).await?;
        tx.commit().await?;
        let expired_ids: Vec<String> = store
            .expired("tenant_a")
            .await?
            .into_iter()
            .map(|(_, record, _)| record.id)
            .collect();
        assert_eq!(
            expired_ids,
            ["d".repeat(32), "b".repeat(32), "c".repeat(32)]
        );
        let mut tx = store.database.tenant("tenant_a").await?;
        sqlx::query("DELETE FROM pengolo_records WHERE tenant_id='tenant_a' AND kind='file' AND expires_at IN (1, 2)")
            .execute(&mut *tx).await?;
        tx.commit().await?;
        let before = now();
        let renewed = store
            .refresh_file_retention("tenant_a", &file, false)
            .await?;
        assert!(
            renewed.expires_at.is_some_and(|expiry| expiry >=
                before + crate::domain::pengolo::NORMAL_TTL_MS)
        );
        assert_eq!(
            renewed.updated_at, file.updated_at,
            "Reads must not move pagination cursors"
        );
        assert!(
            store
                .refresh_file_retention("tenant_b", &file, false)
                .await
                .is_err()
        );
        let mut wrong_scope = file.clone();
        wrong_scope.project_id = Some("other".into());
        assert!(
            store
                .refresh_file_retention("tenant_a", &wrong_scope, false)
                .await
                .is_err()
        );
        let objects = DelayedObjects::default();
        assert!(
            !store
                .purge_file("tenant_a", &file.id, false, false, &objects)
                .await?
        );
        let mut tx = store.database.tenant("tenant_a").await?;
        let deadline: i64 = sqlx::query_scalar("SELECT expires_at FROM pengolo_retention WHERE tenant_id=$1 AND kind='file' AND id=$2 AND NOT temporary").bind("tenant_a").bind(&file.id).fetch_one(&mut *tx).await?;
        assert_eq!(Some(deadline), renewed.expires_at);
        tx.commit().await?;
        let (first, second) = tokio::join!(
            store.refresh_file_retention("tenant_a", &file, false),
            store.refresh_file_retention("tenant_a", &file, false)
        );
        assert!(first?.expires_at >= renewed.expires_at);
        assert!(second?.expires_at >= renewed.expires_at);
        for (id, status, expiry) in [
            ("b", "ready", now() - 1),
            ("c", "uploading", now() + 60000),
            ("d", "deleted", now() + 60000),
        ] {
            let invalid = Record {
                id: id.repeat(32),
                expires_at: Some(expiry),
                data: json!({"status":status,"key":"tenant_a/alice/invalid.pdf"}),
                ..file.clone()
            };
            store
                .save("tenant_a", Collection::File, &invalid, false, None)
                .await?;
            assert!(
                store
                    .refresh_file_retention("tenant_a", &invalid, false)
                    .await
                    .is_err()
            );
        }
        let temporary = store
            .save("tenant_a", Collection::File, &file, true, None)
            .await?;
        assert_eq!(
            store
                .refresh_file_retention("tenant_a", &temporary, true)
                .await?
                .expires_at,
            temporary.expires_at
        );
        let waiting = Record {
            id: "e".repeat(32),
            expires_at: Some(now() + 60000),
            ..file.clone()
        };
        let waiting = store
            .save("tenant_a", Collection::File, &waiting, false, None)
            .await?;
        let mut tx = store.database.tenant("tenant_a").await?;
        sqlx::query("SELECT id FROM pengolo_records WHERE tenant_id=$1 AND kind='file' AND id=$2 FOR UPDATE").bind("tenant_a").bind(&waiting.id).fetch_one(&mut *tx).await?;
        let reader_store = std::sync::Arc::clone(&store);
        let mut reader = tokio::spawn(async move {
            reader_store
                .refresh_file_retention("tenant_a", &waiting, false)
                .await
        });
        assert!(
            tokio::time::timeout(
                std::time::Duration::from_millis(50),
                &mut reader
            )
            .await
            .is_err()
        );
        let expired_at = now();
        sqlx::query("UPDATE pengolo_records SET expires_at=$1 WHERE tenant_id=$2 AND kind='file' AND id=$3").bind(expired_at).bind("tenant_a").bind("e".repeat(32)).execute(&mut *tx).await?;
        sqlx::query("UPDATE pengolo_retention SET expires_at=$1 WHERE tenant_id=$2 AND kind='file' AND id=$3 AND NOT temporary").bind(expired_at).bind("tenant_a").bind("e".repeat(32)).execute(&mut *tx).await?;
        tx.commit().await?;
        assert!(
            reader.await?.is_err(),
            "Waiting for a lock cannot revive an expired file"
        );
        Ok(())
    }

    #[tokio::test]
    async fn library_search_normalizes_accents_and_typos_before_scoped_pagination()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let store = PgPengoloStore::new(database);
        let file = Record {
            id: "a".repeat(32),
            owner_id: "alice".into(),
            project_id: None,
            expires_at: Some(now() + 60000),
            revision: 1,
            updated_at: 0,
            data: json!({"uploadPolicy":"contract","name":"Charte des Éxamens de l’Université.pdf", "status":"ready"}),
        };
        store
            .save("tenant_a", Collection::File, &file, false, None)
            .await?;
        for (tenant, id, owner, project, expiry) in [
            ("tenant_b", "b", "alice", None, now() + 60000),
            ("tenant_a", "c", "bob", None, now() + 60000),
            ("tenant_a", "d", "alice", Some("private"), now() + 60000),
            ("tenant_a", "e", "alice", None, now() - 1),
        ] {
            store
                .save(
                    tenant,
                    Collection::File,
                    &Record {
                        id: format!("{id:0>32}"),
                        owner_id: owner.into(),
                        project_id: project.map(str::to_owned),
                        expires_at: Some(expiry),
                        ..file.clone()
                    },
                    false,
                    None,
                )
                .await?;
        }
        fn project_files(after: Option<&str>) -> RecordQuery<'_> {
            RecordQuery {
                tenant: "tenant_a",
                collection: Collection::File,
                upload_pin: Some("contract"),
                project: Some("private"),
                owner: "bob",
                search: "",
                after,
                limit: 50,
            }
        }
        for (marker, status) in [("f", "uploading"), ("e", "rejected")] {
            let id = marker.repeat(32);
            let pending = Record {
                id: id.clone(),
                project_id: Some("private".into()),
                data: json!({"uploadPolicy":"contract","name":"private.pdf","status":status}),
                ..file.clone()
            };
            store
                .save("tenant_a", Collection::File, &pending, false, None)
                .await?;
            let visible = store.list_scoped(project_files(None)).await?;
            assert_eq!(visible.len(), 1);
            assert!(visible.iter().all(
                |entry| entry.data.get("status") == Some(&json!("ready"))
            ));
            assert!(
                store
                    .list_scoped(project_files(Some(id.as_str())))
                    .await?
                    .is_empty()
            );
        }
        for index in 0..12 {
            store
                .save(
                    "tenant_a",
                    Collection::File,
                    &Record {
                        id: format!("{index:032x}"),
                        data: if index==0 {json!({"status":"ready","uploadPolicy":"stale","name":"Charte des Éxamens de l’Université.pdf"})}else{json!({"status":"ready","uploadPolicy":"contract","name":"Unrelated archive.pdf"})},
                        ..file.clone()
                    },
                    false,
                    None,
                )
                .await?;
        }
        for query in [
            "EXAMENS",
            "éxamens",
            "e\u{301}xamens",
            "universite",
            "charte exmaens",
            "charte examens",
        ] {
            let page = store
                .list_scoped(RecordQuery {
                    tenant: "tenant_a",
                    collection: Collection::File,
                    upload_pin: Some("contract"),
                    project: None,
                    owner: "alice",
                    search: query,
                    after: None,
                    limit: 1,
                })
                .await?;
            assert_eq!(
                page.first().map(|record| record.id.as_str()),
                Some("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
                "query: {query}"
            );
            assert_eq!(page.len(), 1);
        }
        let page = store
            .list_scoped(RecordQuery {
                tenant: "tenant_a",
                collection: Collection::File,
                upload_pin: Some("contract"),
                project: None,
                owner: "alice",
                search: "exmaens",
                after: Some("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
                limit: 1,
            })
            .await?;
        assert!(page.is_empty());
        Ok(())
    }

    #[tokio::test]
    async fn project_edits_preserve_superior_access_under_the_lifecycle_lock()
    -> Result<()> {
        use crate::adapters::outbound::database::iam::PgIamStore;
        use crate::application::ports::iam_store::IamStore;

        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        let iam = PgIamStore::new(database.clone());
        for tenant in ["tenant_a", "tenant_b"] {
            iam.create_user(tenant, "owner", true).await?;
            iam.create_roles(tenant, &["staff", "lead", "director", "other"])
                .await?;
            iam.assign_role_to_user(tenant, "owner", "staff").await?;
        }
        iam.set_role_parent("tenant_a", "staff", "lead", true)
            .await?;
        iam.set_role_parent("tenant_a", "lead", "director", true)
            .await?;
        let store = PgPengoloStore::new(database);
        let mut project = Record {
            id: "a".repeat(32),
            owner_id: "owner".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 0,
            data: json!({"name":"Investigation","shared":true,"roles":["staff","other"]}),
        };
        store
            .save_project("tenant_a", &project, None, &EmptyAccess)
            .await?;
        project.data =
            json!({"name":"Renamed","shared":true,"roles":["other"]});
        assert!(
            store
                .save_project("tenant_a", &project, Some(1), &EmptyAccess)
                .await
                .is_err(),
            "Removing a junior grant must not revoke its direct or transitive superiors"
        );
        let unchanged = store
            .get("tenant_a", Collection::Project, &project.id, false)
            .await?
            .context("Project missing")?;
        assert_eq!(unchanged.revision, 1);
        assert_eq!(unchanged.data.get("name"), Some(&json!("Investigation")));
        project.data =
            json!({"name":"Renamed","shared":true,"roles":["lead","other"]});
        let saved = store
            .save_project("tenant_a", &project, Some(1), &EmptyAccess)
            .await?;
        assert_eq!(saved.revision, 2);
        project.data = json!({"name":"Renamed","shared":true,"roles":["director","other"]});
        assert!(
            store
                .save_project("tenant_a", &project, Some(2), &EmptyAccess)
                .await
                .is_err(),
            "Preserving only the highest role must not revoke an intermediate superior"
        );
        store
            .save_project("tenant_b", &project, None, &EmptyAccess)
            .await?;
        project.data =
            json!({"name":"Tenant isolated","shared":true,"roles":["other"]});
        assert!(
            store
                .save_project("tenant_b", &project, Some(1), &EmptyAccess)
                .await
                .is_ok()
        );
        Ok(())
    }

    #[tokio::test]
    async fn generation_reservation_validates_before_waiting_for_the_pool()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect_with_limit(
            &format!(
                "postgres://galadril_app:galadril_app@{}:{}/postgres",
                container.get_host().await?,
                container.get_host_port_ipv4(5432).await?,
            ),
            1,
        )
        .await?;
        database.verify_security().await?;
        let store = PgPengoloStore::new(database.clone());
        let input = SendInput::parse(json!({
            "idempotencyKey": "12345678-1234-1234-1234-123456789abc",
            "prompt": "hello",
            "modelAlias": "local",
        }))?;
        let invalid = SendInput {
            idempotency_key: "invalid-uuid".into(),
            ..input.clone()
        };
        let capability = "a".repeat(64);
        let occupied = database.tenant("tenant_a").await?;
        let invalid_result = tokio::time::timeout(
            std::time::Duration::from_secs(1),
            store.reserve("tenant_b", "actor", &invalid, &capability),
        )
        .await
        .context("Invalid UUID waited on an occupied tenant pool")?;
        assert!(invalid_result.is_err_and(|error| {
            error.downcast_ref::<uuid::Error>().is_some()
        }));
        assert!(
            tokio::time::timeout(
                std::time::Duration::from_millis(25),
                store.reserve("tenant_b", "actor", &input, &capability),
            )
            .await
            .is_err(),
            "The valid attempt must wait until the transaction returns its lease"
        );
        occupied.rollback().await?;
        let saved = store
            .reserve("tenant_b", "actor", &input, &capability)
            .await?;
        assert!(saved.created);
        assert!(
            store
                .get("tenant_a", Collection::Chat, &saved.chat.id, false)
                .await?
                .is_none()
        );
        Ok(())
    }

    #[tokio::test]
    async fn first_turn_is_atomic_idempotent_and_temporary_state_is_separate()
    -> anyhow::Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let host = container.get_host().await?;
        let port = container.get_host_port_ipv4(5432).await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{host}:{port}/postgres"
        ))
        .await?;
        database.verify_security().await?;
        let store = PgPengoloStore::new(database);
        let input = SendInput::parse(
            serde_json::json!({"idempotencyKey":"12345678-1234-1234-1234-123456789abc","prompt":"hello","modelAlias":"local"}),
        )?;
        let first = store
            .reserve("tenant_a", "actor", &input, &"a".repeat(64))
            .await?;
        assert!(first.created);
        let persisted = store
            .get("tenant_a", Collection::Chat, &first.chat.id, false)
            .await?
            .context("Missing reserved conversation")?;
        assert_eq!(
            serde_json::to_value(&first.chat)?,
            serde_json::to_value(&persisted)?,
        );
        let retry = store
            .reserve("tenant_a", "actor", &input, &"b".repeat(64))
            .await?;
        assert!(!retry.created);
        assert_eq!(first.chat.id, retry.chat.id);
        assert_eq!(
            store
                .list("tenant_a", Collection::Chat, None, 50)
                .await?
                .len(),
            1
        );
        for temporary in [false, true] {
            let mut interactive = input.clone();
            interactive.idempotency_key = uuid::Uuid::new_v4().to_string();
            interactive.temporary = temporary;
            let generation = store
                .reserve("tenant_a", "actor", &interactive, &"d".repeat(64))
                .await?;
            let progress = OutputEvent {
                sequence: 1,
                kind: "activity".into(),
                content: serde_json::to_string(&json!({
                    "type": "phase", "phase": "thinking", "agent_id": null
                }))?,
            };
            store
                .append(
                    "tenant_a",
                    &generation.generation.id,
                    temporary,
                    &progress,
                )
                .await?;
            let replay = store
                .events("tenant_a", &generation.generation.id, temporary, 0)
                .await?;
            assert_eq!(replay.len(), 1);
            assert!(replay.first().is_some_and(|event| {
                event.kind == "activity" && event.content == progress.content
            }));
            let page_size = i32::from(
                crate::application::ports::pengolo_store::OUTPUT_REPLAY_PAGE_SIZE,
            );
            for sequence in 2..page_size {
                store
                    .append(
                        "tenant_a",
                        &generation.generation.id,
                        temporary,
                        &OutputEvent {
                            sequence,
                            ..progress.clone()
                        },
                    )
                    .await?;
            }
            for (sequence, kind, content) in [
                (page_size, "content", "🔎 Base"),
                (page_size + 1, "tool", "date_interval"),
                (page_size + 2, "completed", ""),
            ] {
                store
                    .append(
                        "tenant_a",
                        &generation.generation.id,
                        temporary,
                        &OutputEvent {
                            sequence,
                            kind: kind.into(),
                            content: content.into(),
                        },
                    )
                    .await?;
            }
            let first_page = store
                .events("tenant_a", &generation.generation.id, temporary, 0)
                .await?;
            assert!(
                first_page
                    .iter()
                    .map(|event| event.sequence)
                    .eq(1..=page_size)
            );
            let last_sequence =
                first_page.last().context("Missing first page")?.sequence;

            let second_page = store
                .events(
                    "tenant_a",
                    &generation.generation.id,
                    temporary,
                    last_sequence,
                )
                .await?;
            assert!(
                second_page
                    .iter()
                    .map(|event| (event.sequence, event.kind.as_str()))
                    .eq([
                        (page_size + 1, "tool"),
                        (page_size + 2, "completed")
                    ])
            );
            assert!(
                store
                    .events(
                        "tenant_b",
                        &generation.generation.id,
                        temporary,
                        last_sequence
                    )
                    .await?
                    .is_empty()
            );

            let persisted = store
                .get(
                    "tenant_a",
                    Collection::Chat,
                    &generation.chat.id,
                    temporary,
                )
                .await?
                .context("Missing completed chat")?;
            assert_eq!(
                persisted.data.pointer("/messages/1/toolCheckpoints"),
                Some(&json!([{"offset":7,"operation":"date_interval"}]))
            );
            interactive.idempotency_key = uuid::Uuid::new_v4().to_string();
            interactive.chat_id = Some(generation.chat.id.clone());
            let next_turn = store
                .reserve("tenant_a", "actor", &interactive, &"e".repeat(64))
                .await?;
            let next_persisted = store
                .get(
                    "tenant_a",
                    Collection::Chat,
                    &next_turn.chat.id,
                    temporary,
                )
                .await?
                .context("Missing revised conversation")?;
            assert!(next_turn.created);
            assert_eq!(
                persisted.revision.checked_add(1),
                Some(next_turn.chat.revision)
            );
            assert_eq!(
                serde_json::to_value(&next_turn.chat)?,
                serde_json::to_value(&next_persisted)?,
            );
            store
                .remove(
                    "tenant_a",
                    Collection::Chat,
                    &generation.chat.id,
                    temporary,
                )
                .await?;
        }
        assert!(
            store
                .get("tenant_b", Collection::Chat, &first.chat.id, false)
                .await?
                .is_none()
        );
        let mut changed = input.clone();
        changed.prompt = "different".into();
        assert!(
            store
                .reserve("tenant_a", "actor", &changed, &"a".repeat(64))
                .await
                .is_err()
        );
        changed.idempotency_key = uuid::Uuid::new_v4().to_string();
        changed.temporary = true;
        let transient = store
            .reserve("tenant_a", "actor", &changed, &"c".repeat(64))
            .await?;
        assert!(
            store
                .get("tenant_a", Collection::Chat, &transient.chat.id, false)
                .await?
                .is_none()
        );
        assert_eq!(
            store
                .list("tenant_a", Collection::Chat, None, 50)
                .await?
                .len(),
            1
        );
        let event = OutputEvent {
            sequence: 1,
            kind: "content".into(),
            content: "answer".into(),
        };
        store
            .append("tenant_a", &first.generation.id, false, &event)
            .await?;
        store
            .append("tenant_a", &first.generation.id, false, &event)
            .await?;
        assert_eq!(
            store
                .events("tenant_a", &first.generation.id, false, 0)
                .await?
                .len(),
            1
        );
        assert!(
            store
                .append(
                    "tenant_a",
                    &first.generation.id,
                    false,
                    &OutputEvent {
                        sequence: 3,
                        ..event
                    }
                )
                .await
                .is_err()
        );
        store
            .append(
                "tenant_a",
                &first.generation.id,
                false,
                &OutputEvent {
                    sequence: 2,
                    kind: "completed".into(),
                    content: String::new(),
                },
            )
            .await?;
        let mut moved = store
            .get("tenant_a", Collection::Chat, &first.chat.id, false)
            .await?
            .context("Missing chat")?;
        moved.project_id = Some("project".into());
        store
            .save(
                "tenant_a",
                Collection::Chat,
                &moved,
                false,
                Some(moved.revision),
            )
            .await?;
        assert_eq!(
            store
                .get(
                    "tenant_a",
                    Collection::Generation,
                    &first.generation.id,
                    false
                )
                .await?
                .context("Missing generation")?
                .project_id
                .as_deref(),
            Some("project")
        );
        store
            .remove("tenant_a", Collection::Chat, &first.chat.id, false)
            .await?;
        assert!(
            store
                .get(
                    "tenant_a",
                    Collection::Generation,
                    &first.generation.id,
                    false
                )
                .await?
                .is_none()
        );
        assert!(
            store
                .events("tenant_a", &first.generation.id, false, 0)
                .await?
                .is_empty()
        );
        store
            .expire_temporary("tenant_a", "actor", &transient.chat.id)
            .await?;
        assert!(
            store
                .get("tenant_a", Collection::Chat, &transient.chat.id, true)
                .await?
                .is_none()
        );
        assert!(store.resolve_capability(&"c".repeat(64)).await.is_err());
        let project = Record {
            id: "a".repeat(32),
            owner_id: "actor".into(),
            project_id: None,
            expires_at: None,
            revision: 1,
            updated_at: 0,
            data: json!({"roles":[],"shared":false}),
        };
        let file = Record {
            id: "d".repeat(32),
            owner_id: "actor".into(),
            project_id: None,
            expires_at: Some(now() + 10000),
            revision: 1,
            updated_at: 0,
            data: json!({"name":"report.pdf","originalName":"report.pdf"}),
        };
        let one = store.reserve_file("tenant_a", &file, false).await?;
        let two = store
            .reserve_file(
                "tenant_a",
                &Record {
                    id: "e".repeat(32),
                    ..file.clone()
                },
                false,
            )
            .await?;
        assert_eq!(
            one.data.get("name").and_then(Value::as_str),
            Some("report.pdf")
        );
        assert_eq!(
            two.data.get("name").and_then(Value::as_str),
            Some("report (1).pdf")
        );
        let saved = store
            .save_project("tenant_a", &project, None, &EmptyAccess)
            .await?;
        assert_eq!(saved.revision, 1);
        assert!(
            store
                .save_project("tenant_a", &project, Some(2), &EmptyAccess)
                .await
                .is_err()
        );
        Ok(())
    }
    #[derive(Default)]
    struct DelayedObjects {
        started: tokio::sync::Notify,
        released: tokio::sync::Notify,
        deletions: std::sync::atomic::AtomicUsize,
    }

    #[async_trait::async_trait]
    impl crate::application::ports::pengolo_store::PengoloObjects
        for DelayedObjects
    {
        async fn write_staging(
            &self,
            _: &crate::application::ports::pengolo_store::StagedFile<'_>,
            _: axum::body::Bytes,
        ) -> Result<()> {
            anyhow::bail!("Unexpected generated file")
        }

        async fn upload_url(
            &self,
            _: &crate::application::ports::pengolo_store::StagedFile<'_>,
        ) -> Result<(String, std::collections::BTreeMap<String, String>)>
        {
            anyhow::bail!("Unexpected upload signing")
        }

        async fn finalize(
            &self,
            _: &crate::application::ports::pengolo_store::StagedFile<'_>,
        ) -> Result<i64> {
            self.started.notify_one();
            self.released.notified().await;
            Ok(now())
        }

        async fn delete_staging(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn read(
            &self,
            _: &str,
            _: &str,
        ) -> Result<crate::application::ports::pengolo_store::FileChunks>
        {
            anyhow::bail!("Unexpected file read")
        }

        async fn download_url(
            &self,
            _: &str,
            _: &str,
            _: u64,
        ) -> Result<String> {
            anyhow::bail!("Unexpected download signing")
        }

        async fn delete(&self, _: &str) -> Result<()> {
            self.deletions
                .fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            Ok(())
        }
    }

    #[tokio::test]
    async fn file_promotion_returns_persisted_metadata_for_idempotent_retries()
    -> Result<()> {
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let mut tx = database.tenant("tenant_a").await?;
        sqlx::query("CREATE FUNCTION delay_pengolo_write() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(0.02); RETURN NEW; END $$")
            .execute(&mut *tx).await?;
        for table in ["pengolo_records", "pengolo_ephemeral_records"] {
            sqlx::query(AssertSqlSafe(format!("CREATE TRIGGER delayed_write AFTER INSERT OR UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION delay_pengolo_write()")))
                .execute(&mut *tx).await?;
        }
        tx.commit().await?;
        let store = PgPengoloStore::new(database.clone());
        let objects = DelayedObjects::default();
        for (temporary, private, confidential, id) in [
            (false, false, false, "a"),
            (true, false, false, "c"),
            (false, true, false, "b"),
            (false, false, true, "d"),
        ] {
            let record = Record {
                id: id.repeat(32),
                owner_id: "actor".into(),
                project_id: None,
                expires_at: Some(now() + 60000),
                revision: 1,
                updated_at: 0,
                data: json!({"name":"proof.txt","mime":"text/plain","size":5,"key":"tenant_a/actor/pengolo/proof","stagingKey":"tenant_a/actor/pengolo/staged","stagingExpiresAt":now()+60000,"checksum":"checksum","status":"uploading","privateContext":private,"compilerConfidential":confidential}),
            };
            let record =
                store.reserve_file("tenant_a", &record, temporary).await?;
            let reserved = store
                .get("tenant_a", Collection::File, &record.id, temporary)
                .await?
                .context("Missing reserved file")?;
            assert_eq!(
                serde_json::to_value(&record)?,
                serde_json::to_value(&reserved)?
            );
            let file = StagedFile {
                generated: false,
                tenant: "tenant_a",
                owner: "actor",
                source: "tenant_a/actor/pengolo/staged",
                destination: "tenant_a/actor/pengolo/proof",
                mime: "text/plain",
                size: 5,
                name: "proof.txt",
                checksum: "checksum",
            };
            objects.released.notify_one();
            let promoted = store
                .promote_file(
                    "tenant_a", &record, temporary, &file, &objects, None,
                )
                .await?;
            let mut tx = database.tenant("tenant_a").await?;
            let enqueued: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM retrieval_jobs WHERE tenant_id = $1 AND source_id = $2)",
            )
            .bind("tenant_a")
            .bind(&record.id)
            .fetch_one(&mut *tx)
            .await?;
            assert_eq!(enqueued, !temporary && !confidential);
            tx.commit().await?;
            let persisted = store
                .get("tenant_a", Collection::File, &record.id, temporary)
                .await?
                .context("Missing promoted file")?;
            assert_eq!(
                serde_json::to_value(&promoted)?,
                serde_json::to_value(&persisted)?
            );
            let retried = store
                .promote_file(
                    "tenant_a", &record, temporary, &file, &objects, None,
                )
                .await?;
            assert_eq!(
                serde_json::to_value(&promoted)?,
                serde_json::to_value(&retried)?
            );
            let saved = store
                .save(
                    "tenant_a",
                    Collection::File,
                    &promoted,
                    temporary,
                    Some(promoted.revision),
                )
                .await?;
            let persisted = store
                .get("tenant_a", Collection::File, &record.id, temporary)
                .await?
                .context("Missing saved file")?;
            assert_eq!(
                serde_json::to_value(&saved)?,
                serde_json::to_value(&persisted)?
            );
        }
        Ok(())
    }

    #[tokio::test]
    async fn file_expiration_cannot_race_promotion_or_leave_an_orphan()
    -> Result<()> {
        use std::sync::Arc;
        use std::sync::atomic::Ordering;
        use std::time::Duration;

        use crate::application::ports::pengolo_store::StagedFile;
        let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        let store = Arc::new(PgPengoloStore::new(database));
        let objects = Arc::new(DelayedObjects::default());
        let id = "f".repeat(32);
        let record = Record {
            id: id.clone(),
            owner_id: "actor".into(),
            project_id: None,
            expires_at: Some(now() + 1000),
            revision: 1,
            updated_at: now(),
            data: json!({"name":"proof.txt","mime":"text/plain","size":5,"key":"tenant_a/actor/pengolo/proof","stagingKey":"tenant_a/actor/pengolo/staged","stagingExpiresAt":now()+1000,"checksum":"checksum","status":"uploading"}),
        };
        let record = store.reserve_file("tenant_a", &record, false).await?;
        let worker_store = Arc::clone(&store);
        let worker_objects = Arc::clone(&objects);
        let promotion = tokio::spawn(async move {
            worker_store
                .promote_file(
                    "tenant_a",
                    &record,
                    false,
                    &StagedFile {
                        generated: false,
                        tenant: "tenant_a",
                        owner: "actor",
                        source: "tenant_a/actor/pengolo/staged",
                        destination: "tenant_a/actor/pengolo/proof",
                        mime: "text/plain",
                        size: 5,
                        name: "proof.txt",
                        checksum: "checksum",
                    },
                    worker_objects.as_ref(),
                    None,
                )
                .await
        });
        objects.started.notified().await;
        tokio::time::sleep(Duration::from_millis(1100)).await;
        let cleaner_store = Arc::clone(&store);
        let cleaner_objects = Arc::clone(&objects);
        let cleaner_id = id.clone();
        let mut cleanup = tokio::spawn(async move {
            cleaner_store
                .purge_file(
                    "tenant_a",
                    &cleaner_id,
                    false,
                    false,
                    cleaner_objects.as_ref(),
                )
                .await
        });
        assert!(
            tokio::time::timeout(Duration::from_millis(50), &mut cleanup)
                .await
                .is_err()
        );
        objects.released.notify_one();
        assert!(
            promotion.await?.is_err(),
            "Expired reservations cannot become ready"
        );
        assert!(cleanup.await??);
        assert_eq!(objects.deletions.load(Ordering::SeqCst), 1);
        assert!(
            store
                .get("tenant_a", Collection::File, &id, false)
                .await?
                .is_none()
        );
        Ok(())
    }
}
