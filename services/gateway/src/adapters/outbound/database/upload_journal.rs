//! Transactional reservations and optimistic publication fencing under tenant
//! RLS.

use anyhow::{Context, Result, ensure};
use serde_json::Value;

use super::connection::Database;
use crate::application::ports::upload_journal::UploadJournal;
use crate::application::usecases::authorization::QueryContext;
use crate::domain::upload::Session;

pub(crate) struct PgUploads(pub Database);

/// Both transfer paths share a tenant-scoped quota lock. Each insertion occurs
/// before releasing that lock; retries return without charging again.
pub(super) async fn check_capacity(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    tenant: &str,
    owner: &str,
    bytes: i64,
) -> Result<()> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 200012))")
        .bind(tenant)
        .execute(&mut **tx)
        .await?;
    let now = chrono::Utc::now().timestamp_millis();
    sqlx::query("DELETE FROM document_upload_charges WHERE tenant_id=$1 AND expires_ms<=$2")
        .bind(tenant).bind(now).execute(&mut **tx).await?;
    let available:bool=sqlx::query_scalar(
        "WITH active AS (
           SELECT owner_id,bytes,(ticket->>'state' IN ('reserved','verifying','promoting')) pending
             FROM ingestion_uploads WHERE tenant_id=$1 AND expires_ms>$4
           UNION ALL
           SELECT c.owner_id,c.bytes,(EXISTS(
                SELECT 1 FROM pengolo_records r WHERE r.tenant_id=$1 AND r.kind='file' AND r.id=c.reservation_id AND r.data->>'status'='uploading'
                UNION ALL
                SELECT 1 FROM pengolo_ephemeral_records r WHERE r.tenant_id=$1 AND r.kind='file' AND r.id=c.reservation_id AND r.data->>'status'='uploading'
           )) pending FROM document_upload_charges c WHERE c.tenant_id=$1 AND c.expires_ms>$4
         ) SELECT count(*)<2048 AND coalesce(sum(bytes),0)+$3::bigint<=4294967296
             AND count(*) FILTER(WHERE owner_id=$2)<256
             AND coalesce(sum(bytes) FILTER(WHERE owner_id=$2),0)+$3::bigint<=1073741824
             AND count(*) FILTER(WHERE owner_id=$2 AND pending)<64 FROM active"
    ).bind(tenant).bind(owner).bind(bytes).bind(now).fetch_one(&mut **tx).await?;
    ensure!(available, "Upload quota exhausted");
    Ok(())
}

#[async_trait::async_trait]
impl UploadJournal for PgUploads {
    async fn reserve(
        &self,
        s: &Session,
        facts: &QueryContext,
    ) -> Result<Session> {
        let mut tx = self.0.tenant(&s.tenant).await?;
        sqlx::query(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 200012))",
        )
        .bind(&s.tenant)
        .execute(&mut *tx)
        .await?;
        let existing:Option<Value>=sqlx::query_scalar(
            "SELECT ticket FROM ingestion_uploads WHERE tenant_id=$1 AND owner_id=$2 AND idempotency_key=$3"
        ).bind(&s.tenant).bind(&s.owner).bind(&s.file.idempotency_key).fetch_optional(&mut *tx).await?;
        if let Some(value) = existing {
            let original: Session = serde_json::from_value(value)?;
            ensure!(
                original.same_request(s),
                "Conflicting upload reservation"
            );
            tx.commit().await?;
            return Ok(original);
        }
        check_capacity(&mut tx, &s.tenant, &s.owner, s.file.size).await?;
        sqlx::query("INSERT INTO ingestion_uploads(tenant_id,owner_id,idempotency_key,staging_key,object_key,bytes,expires_ms,ticket,facts)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)")
            .bind(&s.tenant).bind(&s.owner).bind(&s.file.idempotency_key)
            .bind(&s.staging).bind(&s.object).bind(s.file.size).bind(s.expires)
            .bind(serde_json::to_value(s)?).bind(serde_json::to_value(facts)?)
            .execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(s.clone())
    }

    async fn find(&self, tenant: &str, key: &str) -> Result<Option<Session>> {
        let mut tx = self.0.tenant(tenant).await?;
        let value:Option<Value>=sqlx::query_scalar("SELECT ticket FROM ingestion_uploads WHERE tenant_id=$1 AND staging_key=$2")
            .bind(tenant).bind(key).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        Ok(value.map(serde_json::from_value).transpose()?)
    }

    async fn by_object(
        &self,
        tenant: &str,
        object: &str,
    ) -> Result<Option<(Session, QueryContext)>> {
        let mut tx = self.0.tenant(tenant).await?;
        let value:Option<(Value,Value)>=sqlx::query_as("SELECT ticket,facts FROM ingestion_uploads WHERE tenant_id=$1 AND object_key=$2")
            .bind(tenant).bind(object).fetch_optional(&mut *tx).await?;
        tx.commit().await?;
        value
            .map(|(s, c)| {
                Ok((serde_json::from_value(s)?, serde_json::from_value(c)?))
            })
            .transpose()
    }

    async fn is_admitted(&self, tenant: &str, key: &str) -> Result<bool> {
        let mut tx = self.0.tenant(tenant).await?;
        let admitted:bool=sqlx::query_scalar("SELECT EXISTS(SELECT 1 FROM ingestion_uploads WHERE tenant_id=$1 AND object_key=$2 AND ticket->>'state' IN ('admitted','publishing','published'))")
            .bind(tenant).bind(key).fetch_one(&mut *tx).await?;
        tx.commit().await?;
        Ok(admitted)
    }

    async fn claim_expired(&self, now: i64) -> Result<Option<Session>> {
        let Some(tenant) = self.0.ingestion_tenant(now).await? else {
            return Ok(None);
        };
        let mut tx = self.0.tenant(&tenant).await?;
        // Claim the journal row first, as in save. Competing finalizers
        // either committed admission before this read or lose their CAS.
        let row:Option<Value>=sqlx::query_scalar(
            "SELECT u.ticket FROM ingestion_uploads u
             JOIN ingestion_reconciliation c ON c.tenant_id=u.tenant_id AND c.locator=u.ticket->>'delegation'
             WHERE c.tenant_id=$1 AND c.due_ms<=$2 AND u.expires_ms<=$2
               AND (u.ticket->>'lease_until')::bigint<=$2
             ORDER BY c.due_ms,c.locator LIMIT 1 FOR UPDATE OF u SKIP LOCKED"
        ).bind(&tenant).bind(now).fetch_optional(&mut *tx).await?;
        let Some(row) = row else {
            return Ok(None);
        };
        let mut session: Session = serde_json::from_value(row)?;
        session.close_expired(now)?;
        let current = session.generation;
        session.generation =
            current.checked_add(1).context("Upload version exhausted")?;
        let updated=sqlx::query(
            "UPDATE ingestion_uploads SET generation=$4,ticket=$5 WHERE tenant_id=$1 AND staging_key=$2 AND generation=$3"
        ).bind(&tenant).bind(&session.staging).bind(current).bind(session.generation)
            .bind(serde_json::to_value(&session)?).execute(&mut *tx).await?;
        ensure!(updated.rows_affected() == 1, "Concurrent upload change");
        sqlx::query("UPDATE ingestion_reconciliation SET due_ms=$3 WHERE tenant_id=$1 AND locator=$2")
            .bind(&tenant).bind(&session.delegation).bind(session.lease_until).execute(&mut *tx).await?;
        tx.commit().await?;
        Ok(Some(session))
    }

    async fn save(&self, s: &mut Session) -> Result<()> {
        let mut tx = self.0.tenant(&s.tenant).await?;
        let next = s
            .generation
            .checked_add(1)
            .context("Upload version exhausted")?;
        // The issuer determines whether later reads require a live source
        // guard. A retry may advance delivery, never rewrite its authority.
        let updated = sqlx::query(
            "UPDATE ingestion_uploads
             SET generation = $4,
                 ticket = jsonb_set($5::jsonb,'{generation}',to_jsonb($4::bigint))
             WHERE tenant_id = $1 AND staging_key = $2 AND generation = $3
               AND ticket->'file' = $5::jsonb->'file'
               AND ticket->'route' = $5::jsonb->'route'
               AND ticket->'issuer' = $5::jsonb->'issuer'
               AND ticket->'extension' = $5::jsonb->'extension'
               AND ticket->'group' = $5::jsonb->'group'
               AND ticket->'context_hash' = $5::jsonb->'context_hash'
               AND ticket->'delegation' = $5::jsonb->'delegation'",
        )
        .bind(&s.tenant)
        .bind(&s.staging)
        .bind(s.generation)
        .bind(next)
        .bind(serde_json::to_value(&*s)?)
        .execute(&mut *tx)
        .await?;
        ensure!(updated.rows_affected() == 1, "Concurrent upload change");
        use crate::domain::upload::State;
        if s.state == State::Promoting {
            sqlx::query("INSERT INTO ingestion_reconciliation(tenant_id,locator,due_ms) VALUES($1,$2,$3)
                ON CONFLICT(tenant_id,locator) DO UPDATE SET due_ms=excluded.due_ms")
                .bind(&s.tenant).bind(&s.delegation).bind(s.expires.max(s.lease_until)).execute(&mut *tx).await?;
        } else if matches!(s.state, State::Admitted | State::Rejected) {
            sqlx::query("DELETE FROM ingestion_reconciliation WHERE tenant_id=$1 AND locator=$2")
                .bind(&s.tenant).bind(&s.delegation).execute(&mut *tx).await?;
        }
        tx.commit().await?;
        s.generation = next;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use testcontainers_modules::postgres::Postgres;
    use testcontainers_modules::testcontainers::runners::AsyncRunner;
    use testcontainers_modules::testcontainers::{ContainerAsync, ImageExt};

    use super::*;
    use crate::domain::upload::{MAX_UPLOAD_BYTES, State};

    fn session(n: i32) -> Session {
        let mut s = Session::fixture();
        s.tenant = "tenant_a".into();
        s.staging = format!("tenant_a/owner/default/{n:032x}");
        s.object = format!("tenant_a/raw/default/{n:032x}/input.txt");
        s.file.size = MAX_UPLOAD_BYTES;
        s
    }

    async fn database() -> Result<(ContainerAsync<Postgres>, Database)> {
        let container=Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;".to_vec()).with_tag("18.6-alpine").start().await?;
        let database = Database::connect(&format!(
            "postgres://galadril_app:galadril_app@{}:{}/postgres",
            container.get_host().await?,
            container.get_host_port_ipv4(5432).await?
        ))
        .await?;
        database.verify_security().await?;
        Ok((container, database))
    }

    #[tokio::test]
    async fn multitenant_journal_preserves_source_authority() -> Result<()> {
        let (_container, database) = database().await?;
        let journal = PgUploads(database);
        let facts = QueryContext::default();
        let mut original = session(1);
        original.issuer = "acquisition:weather:3".into();
        original.delegation = "first".into();
        original.context_hash =
            crate::application::ports::upload_policy::context_hash(&facts)?;
        journal.reserve(&original, &facts).await?;

        let mutations: [fn(&mut Session); 5] = [
            |s| s.issuer.clear(),
            |s| s.group = "other".into(),
            |s| s.extension = true,
            |s| s.context_hash.clear(),
            |s| s.delegation = "replacement".into(),
        ];
        for change in mutations {
            let mut candidate = original.clone();
            change(&mut candidate);
            candidate.state = State::Promoting;
            assert!(journal.save(&mut candidate).await.is_err());
        }
        let current = journal
            .find(&original.tenant, &original.staging)
            .await?
            .context("Lost upload")?;
        assert!(current.same_request(&original));
        assert_eq!(current.generation, 0);
        assert_eq!(current.delegation, original.delegation);
        assert_eq!(current.state, State::Reserved);
        Ok(())
    }

    #[tokio::test]
    async fn multitenant_quota_serializes_the_last_shared_slot() -> Result<()>
    {
        let (_container, database) = database().await?;
        let mut tx = database.tenant("tenant_a").await?;
        // Document charges and acquisition reservations share a 4 GiB cap.
        // Leave exactly one full upload across all owners in this tenant.
        sqlx::query(
            "INSERT INTO document_upload_charges
                 (tenant_id, owner_id, reservation_id, bytes, expires_ms)
             SELECT 'tenant_a', 'user' || (i % 4)::text, i::text, $1, $2
             FROM generate_series(1,127) AS i",
        )
        .bind(MAX_UPLOAD_BYTES)
        .bind(i64::MAX)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        let journal = PgUploads(database);
        let facts = QueryContext::default();
        let mut first = session(1);
        first.issuer = "acquisition:weather:3".into();
        let second = session(2);
        let mut other = first.clone();
        other.tenant = "tenant_b".into();
        other.staging = other.staging.replace("tenant_a", "tenant_b");
        other.object = other.object.replace("tenant_a", "tenant_b");
        let (a, b, foreign) = tokio::join!(
            journal.reserve(&first, &facts),
            journal.reserve(&second, &facts),
            journal.reserve(&other, &facts),
        );
        assert_ne!(a.is_ok(), b.is_ok());
        let winner = a.or(b)?;
        assert!(foreign?.same_request(&other));
        assert!(
            journal
                .reserve(&winner, &facts)
                .await?
                .same_request(&winner)
        );
        assert!(journal.reserve(&session(3), &facts).await.is_err());
        assert!(
            journal
                .by_object("tenant_b", &winner.object)
                .await?
                .is_none()
        );
        assert!(journal.find("tenant_a", &other.staging).await?.is_none());
        Ok(())
    }

    #[tokio::test]
    async fn reservations_and_terminal_decisions_are_serialized_across_replicas()
    -> Result<()> {
        let (_container, database) = database().await?;
        let journal = PgUploads(database.clone());
        let replica = PgUploads(database);
        let facts = QueryContext::default();
        for n in 0..31 {
            journal.reserve(&session(n), &facts).await?;
        }
        let a = session(31);
        let b = session(32);
        let (one, two) = tokio::join!(
            journal.reserve(&a, &facts),
            replica.reserve(&b, &facts)
        );
        assert_ne!(one.is_ok(), two.is_ok());
        let mut first = one.or(two)?;
        let mut second = replica.reserve(&first, &facts).await?;
        assert!(replica.find("tenant_b", &first.staging).await?.is_none());
        assert!(!journal.is_admitted(&first.tenant, &first.object).await?);
        first.state = State::Cancelled;
        second.state = State::Verifying;
        let (cancel, verify) =
            tokio::join!(journal.save(&mut first), replica.save(&mut second));
        assert_ne!(cancel.is_ok(), verify.is_ok());
        let current = journal
            .find("tenant_a", &first.staging)
            .await?
            .context("missing ticket")?;
        assert_eq!(current.generation, 1);
        assert!(journal.reserve(&session(33), &facts).await.is_err());

        let now = chrono::Utc::now().timestamp_millis();
        let mut stale = session(40);
        stale.tenant = "tenant_c".into();
        stale.staging = "tenant_c/owner/default/expired".into();
        stale.object = "tenant_c/raw/default/expired/input.txt".into();
        stale.delegation = "expired".into();
        stale.expires = now - 1;
        journal.reserve(&stale, &facts).await?;
        stale.state = State::Promoting;
        journal.save(&mut stale).await?;
        assert!(!journal.is_admitted(&stale.tenant, &stale.object).await?);
        let mut release = stale.clone();
        let mut claimed = replica
            .claim_expired(now)
            .await?
            .context("no expired cleanup")?;
        assert_eq!(claimed.state, State::Rejected);
        release.state = State::Admitted;
        assert!(journal.save(&mut release).await.is_err());
        assert!(!journal.is_admitted(&stale.tenant, &stale.object).await?);
        assert!(journal.claim_expired(now).await?.is_none());
        let next = now + 180_000;
        let (left, right) = tokio::join!(
            journal.claim_expired(next),
            replica.claim_expired(next)
        );
        let (left, right) = (left?, right?);
        assert_ne!(left.is_some(), right.is_some());
        assert!(journal.save(&mut claimed).await.is_err());
        let mut winner = left.or(right).context("no cleanup retry")?;
        winner.reason = Some("expired".into());
        journal.save(&mut winner).await?;
        assert!(journal.claim_expired(next + 180_000).await?.is_none());
        Ok(())
    }
}
