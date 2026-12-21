//! Durable one-shot probes and periodic acquisition on the PostgreSQL clock.

use anyhow::{Result, bail, ensure};
use galadril_registry::domain::acquisition::{Source, SourceState};
use sha2::{Digest as _, Sha256};
use sqlx::{Postgres, Transaction};
use uuid::Uuid;

use super::connection::Database;
use crate::application::ports::source_status::{Lease, SourceStatusStore};

#[cfg(test)]
mod tests;

/// One row per tenant and source. No connection parameters, payloads, worker
/// identities or replayable capabilities are retained.
pub(crate) struct PgSourceStatus(pub Database);

fn generation(source: &Source) -> Result<i64> {
    Ok(i64::try_from(source.version)?)
}

fn probe_only(source: &Source) -> Option<bool> {
    match source.state {
        SourceState::Validated | SourceState::Suspended => Some(true),
        SourceState::Active => Some(false),
        SourceState::Draft | SourceState::Revoked | SourceState::Deleted => {
            None
        },
    }
}

fn capability(worker: &str, replica: &str, token: &str) -> Result<Vec<u8>> {
    let mut digest = Sha256::new();
    for field in [worker, replica, token] {
        ensure!(!field.is_empty(), "Missing acquisition identity");
        digest.update(u64::try_from(field.len())?.to_be_bytes());
        digest.update(field.as_bytes());
    }
    Ok(digest.finalize().to_vec())
}

impl PgSourceStatus {
    /// Always lock the source before the operator selection. Concurrent
    /// aliases must agree on both the previous and current grant limits.
    async fn available(
        tx: &mut Transaction<'_, Postgres>,
        tenant: &str,
        source: &Source,
        minimum: u32,
    ) -> Result<bool> {
        let spec = &source.spec;
        ensure!(
            (1..=86400).contains(&minimum) && minimum <= spec.interval_seconds,
            "Invalid acquisition interval"
        );
        sqlx::query(
            "INSERT INTO acquisition_budgets
                 (tenant_id, connection_id, selection_id)
             VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
        )
        .bind(tenant)
        .bind(&spec.connection)
        .bind(&spec.selection)
        .execute(&mut **tx)
        .await?;
        let available = sqlx::query_scalar(
            "SELECT due_at <= clock_timestamp()
                AND claimed_at + make_interval(secs => $4) <= clock_timestamp()
             FROM acquisition_budgets
             WHERE tenant_id = $1 AND connection_id = $2 AND selection_id = $3
             FOR UPDATE",
        )
        .bind(tenant)
        .bind(&spec.connection)
        .bind(&spec.selection)
        .bind(f64::from(minimum))
        .fetch_one(&mut **tx)
        .await?;
        Ok(available)
    }

    /// PostgreSQL also locks the conflicting row when the conditional update
    /// is skipped. Compare deadlines only after the lock has been acquired.
    async fn observe(
        &self,
        tenant: &str,
        source: &Source,
    ) -> Result<Transaction<'static, Postgres>> {
        let mut tx = self.0.tenant(tenant).await?;
        sqlx::query(
            "INSERT INTO acquisition_leases (tenant_id, source_id, generation)
             VALUES ($1, $2, $3)
             ON CONFLICT (tenant_id, source_id) DO UPDATE SET
                 generation = EXCLUDED.generation, phase = 'idle',
                 due_at = '-infinity', expires_at = NULL, queued_until = DEFAULT,
                 capability = NULL, probe = FALSE
             WHERE acquisition_leases.generation < EXCLUDED.generation",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .execute(&mut *tx)
        .await?;
        Ok(tx)
    }

    /// The Registry snapshot and the worker proof are independent. Retain
    /// the generation fence even if this receipt cannot be accepted.
    async fn completion(
        &self,
        tenant: &str,
        source: &Source,
    ) -> Result<(Transaction<'static, Postgres>, bool)> {
        let tx = self.observe(tenant, source).await?;
        let Some(probe) = probe_only(source) else {
            tx.commit().await?;
            bail!("Inactive source");
        };
        Ok((tx, probe))
    }
}

#[async_trait::async_trait]
impl SourceStatusStore for PgSourceStatus {
    async fn reserve_nonce(
        &self,
        tenant: &str,
        worker: &str,
        nonce: &str,
    ) -> Result<()> {
        ensure!(
            nonce.len() == 64 &&
                nonce.bytes().all(|byte| {
                    byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
                }),
            "Invalid worker nonce"
        );
        let mut tx = self.0.tenant(tenant).await?;
        // Serialize the budget even for two different nonces competing for
        // the last slot. The unique constraint independently rejects replay.
        sqlx::query(
            "SELECT pg_advisory_xact_lock(
                 hashtextextended($1::text || ':' || $2::text, 200003))",
        )
        .bind(tenant)
        .bind(worker)
        .execute(&mut *tx)
        .await?;
        sqlx::query(
            "DELETE FROM acquisition_nonces
             WHERE tenant_id = $1 AND worker_id = $2
               AND expires_at <= statement_timestamp()",
        )
        .bind(tenant)
        .bind(worker)
        .execute(&mut *tx)
        .await?;
        let inserted = sqlx::query(
            "INSERT INTO acquisition_nonces
                 (tenant_id, worker_id, digest, expires_at)
             SELECT $1, $2, $3, clock_timestamp() + INTERVAL '90 seconds'
             WHERE (SELECT count(*) FROM acquisition_nonces
                    WHERE tenant_id = $1 AND worker_id = $2) < 4096
             ON CONFLICT DO NOTHING",
        )
        .bind(tenant)
        .bind(worker)
        .bind(Sha256::digest(nonce.as_bytes()).to_vec())
        .execute(&mut *tx)
        .await?;
        ensure!(inserted.rows_affected() == 1, "Worker proof rejected");
        tx.commit().await?;
        Ok(())
    }

    async fn status(&self, tenant: &str, source: &Source) -> Result<String> {
        let mut tx = self.observe(tenant, source).await?;
        let status = sqlx::query_scalar(
            "SELECT CASE
                 WHEN generation <> $3 THEN 'unavailable'
                 WHEN expires_at <= clock_timestamp() THEN 'error'
                 WHEN phase = 'queued' AND queued_until <= clock_timestamp()
                     THEN 'error'
                 WHEN phase = 'queued' OR probe THEN 'testing'
                 WHEN phase IN ('leased', 'checking') THEN 'running'
                 ELSE phase
             END FROM acquisition_leases
             WHERE tenant_id = $1 AND source_id = $2",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(status)
    }

    async fn probe(
        &self,
        tenant: &str,
        source: &Source,
        min_interval_seconds: u32,
    ) -> Result<()> {
        ensure!(probe_only(source) == Some(true), "Probe not permitted");
        let mut tx = self.observe(tenant, source).await?;
        if !Self::available(&mut tx, tenant, source, min_interval_seconds)
            .await?
        {
            tx.commit().await?;
            bail!("Probe unavailable");
        }
        let queued = sqlx::query(
            "UPDATE acquisition_leases SET phase = 'queued',
                 queued_until = clock_timestamp() + INTERVAL '60 seconds',
                 expires_at = NULL, capability = NULL, probe = FALSE
             WHERE tenant_id = $1 AND source_id = $2 AND generation = $3
               AND queued_until <= clock_timestamp()
               AND due_at <= clock_timestamp()
               AND (expires_at IS NULL OR expires_at <= clock_timestamp())",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .execute(&mut *tx)
        .await?;
        ensure!(queued.rows_affected() == 1, "Probe unavailable");
        tx.commit().await?;
        Ok(())
    }

    async fn claim(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        min_interval_seconds: u32,
    ) -> Result<Option<Lease>> {
        let mut tx = self.observe(tenant, source).await?;
        let Some(probe) = probe_only(source) else {
            tx.commit().await?;
            return Ok(None);
        };
        if !Self::available(&mut tx, tenant, source, min_interval_seconds)
            .await?
        {
            tx.commit().await?;
            return Ok(None);
        }
        let token =
            format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
        let updated = sqlx::query(
            "UPDATE acquisition_leases SET phase = 'leased', probe = $4,
                 capability = $5, queued_until = DEFAULT,
                 expires_at = clock_timestamp() + INTERVAL '60 seconds',
                 due_at = clock_timestamp() + make_interval(secs => $6)
             WHERE tenant_id = $1 AND source_id = $2 AND generation = $3
               AND (expires_at IS NULL OR expires_at <= clock_timestamp())
               AND due_at <= clock_timestamp()
               AND (CASE WHEN $4 THEN phase = 'queued'
                    AND queued_until > clock_timestamp()
                    ELSE phase <> 'queued' END)",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .bind(probe)
        .bind(capability(worker, replica, &token)?)
        .bind(f64::from(source.spec.interval_seconds))
        .execute(&mut *tx)
        .await?;
        if updated.rows_affected() == 1 {
            sqlx::query(
                "UPDATE acquisition_budgets SET claimed_at = statement_timestamp(),
                     due_at = statement_timestamp() + make_interval(secs => $4)
                 WHERE tenant_id = $1 AND connection_id = $2 AND selection_id = $3
                 RETURNING claimed_at",
            )
            .bind(tenant)
            .bind(&source.spec.connection)
            .bind(&source.spec.selection)
            .bind(f64::from(min_interval_seconds))
            .fetch_one(&mut *tx)
            .await?;
        }
        tx.commit().await?;
        Ok((updated.rows_affected() == 1).then_some(Lease { token, probe }))
    }

    async fn check(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
    ) -> Result<Lease> {
        let proof = capability(worker, replica, token)?;
        let (mut tx, probe) = self.completion(tenant, source).await?;
        let updated = sqlx::query(
            "UPDATE acquisition_leases SET phase = 'checking'
             WHERE tenant_id = $1 AND source_id = $2 AND generation = $3
               AND probe = $4 AND capability = $5 AND phase = 'leased'
               AND expires_at > clock_timestamp()",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .bind(probe)
        .bind(proof)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        ensure!(updated.rows_affected() == 1, "Invalid source lease");
        Ok(Lease {
            token: token.to_owned(),
            probe,
        })
    }

    async fn finish(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
        result: &str,
    ) -> Result<()> {
        let phase = match result {
            "success" | "absent" => "ready",
            "retry" | "rejected" | "error" => "error",
            _ => bail!("Unknown source outcome"),
        };
        let proof = capability(worker, replica, token)?;
        let (mut tx, probe) = self.completion(tenant, source).await?;
        let updated = sqlx::query(
            "UPDATE acquisition_leases SET phase = $6, capability = NULL,
                 probe = FALSE, expires_at = NULL,
                 due_at = clock_timestamp() + make_interval(secs => $7)
             WHERE tenant_id = $1 AND source_id = $2 AND generation = $3
               AND probe = $4 AND capability = $5 AND phase = 'checking'
               AND expires_at > clock_timestamp()",
        )
        .bind(tenant)
        .bind(&source.id)
        .bind(generation(source)?)
        .bind(probe)
        .bind(proof)
        .bind(phase)
        .bind(f64::from(source.spec.interval_seconds))
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        ensure!(updated.rows_affected() == 1, "Lost source lease");
        Ok(())
    }
}
