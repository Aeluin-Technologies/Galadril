//! PostgreSQL ownership adapter with transaction-local tenant isolation.

use std::num::NonZeroU32;

use serde_json::Value;
use sqlx::postgres::PgPoolOptions;
use sqlx::{PgPool, Postgres, Row, Transaction};
use uuid::Uuid;

use crate::ledger::{
    Claim, ExecutionCommand, ExecutionDiagnostic, ExecutionLease,
    ExecutionLedger, FailureDisposition, LeaseDuration, LedgerError,
    PersistedFailure,
};

/// Idempotent schema provisioned by Vision before creating the runtime pool.
pub const EXECUTION_SCHEMA_SQL: &str = include_str!(
    "../../src/galadril_vision/connectors/postgres/sql/005_execution_lease_fence.sql"
);

// Keep durable result frames within the Kafka publisher's message limit.
const RESULT_WIRE_BYTES: usize = 1_048_576;

const CLAIM: &str = r#"
    INSERT INTO public.pipeline_executions AS execution (
        idempotency_key, command_id, correlation_id, tenant_id, pipeline, step,
        attempt, publication_revision, lease_expires_at, lease_token, status,
        sink_admission_sha256, sink_payload_sha256
    )
    SELECT $1, $2, $3, $4, $5, $6, $7, $8,
           pg_catalog.clock_timestamp() + pg_catalog.make_interval(secs => $9),
           $10, 'running', $12, $13
    WHERE NOT EXISTS (
        SELECT FROM public.pipeline_executions AS legacy
        WHERE legacy.tenant_id = $4 AND legacy.idempotency_key = $11
    ) AND (
        $7 = 0 OR EXISTS (
            SELECT FROM public.pipeline_executions AS known
            WHERE known.tenant_id = $4 AND known.idempotency_key = $1
        )
    )
    ON CONFLICT (idempotency_key) DO UPDATE
    SET status = 'running', attempt = EXCLUDED.attempt, error = NULL,
        lease_token = EXCLUDED.lease_token, retry_pending = FALSE,
        lease_expires_at = pg_catalog.clock_timestamp()
            + pg_catalog.make_interval(secs => $9),
        updated_at = pg_catalog.clock_timestamp()
    WHERE execution.tenant_id = EXCLUDED.tenant_id
      AND execution.publication_revision = EXCLUDED.publication_revision
      AND execution.command_id = EXCLUDED.command_id
      AND execution.correlation_id = EXCLUDED.correlation_id
      AND execution.pipeline = EXCLUDED.pipeline
      AND execution.step = EXCLUDED.step
      AND execution.lease_token IS NOT NULL
      AND execution.sink_admission_sha256 IS NOT DISTINCT FROM EXCLUDED.sink_admission_sha256
      AND execution.sink_payload_sha256 IS NOT DISTINCT FROM EXCLUDED.sink_payload_sha256
      AND (
          (execution.status = 'running' AND execution.attempt = EXCLUDED.attempt
              AND execution.lease_expires_at <= pg_catalog.clock_timestamp())
          OR
          (execution.status = 'failed' AND execution.retry_pending
              AND execution.attempt::BIGINT + 1 = EXCLUDED.attempt)
      )
    RETURNING lease_token, sink_effect_committed
"#;

/// Stores fenced work and replay outcomes in Vision's tenant audit table.
pub struct PostgresExecutionLedger {
    pool: PgPool,
    lease_duration: LeaseDuration,
}

impl PostgresExecutionLedger {
    /// Connects a bounded application pool to the provisioned schema.
    ///
    /// # Errors
    ///
    /// Fails if the pool cannot connect, the schema was not provisioned, or
    /// the authenticated database role can bypass execution row security.
    pub async fn connect(
        database_url: &str,
        max_connections: NonZeroU32,
        lease_duration: LeaseDuration,
    ) -> Result<Self, LedgerError> {
        let pool = PgPoolOptions::new()
            .max_connections(max_connections.get())
            .connect(database_url)
            .await?;
        let enforces_rls: bool = sqlx::query_scalar(
            "SELECT pg_catalog.row_security_active(
                 'public.pipeline_executions'::regclass
             )",
        )
        .fetch_one(&pool)
        .await?;
        if !enforces_rls {
            return Err(LedgerError::UnsafeDatabaseRole);
        }

        Ok(Self {
            pool,
            lease_duration,
        })
    }

    /// Opens a tenant transaction holding the active fence through commit.
    ///
    /// The caller performs durable effects in this transaction. Keep the
    /// critical section limited to PostgreSQL work. Database expiry or local
    /// cancellation still requires independent worker drain supervision.
    ///
    /// # Errors
    ///
    /// Fails if the fence is no longer active or the transaction cannot open.
    pub async fn effect_transaction(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Transaction<'static, Postgres>, LedgerError> {
        let command = lease.command();
        let tenant = command.publication().tenant_id();
        let mut transaction = self.tenant_transaction(tenant).await?;
        let authorized: bool = sqlx::query_scalar(
            "SELECT public.vision_lock_execution_fence($1, $2, $3, $4, $5)",
        )
        .bind(command.idempotency_key())
        .bind(lease.dispatch_token())
        .bind(tenant)
        .bind(command.publication().revision_id())
        .bind(command.attempt())
        .fetch_one(&mut *transaction)
        .await?;
        if !authorized {
            return Err(LedgerError::LeaseLost);
        }

        Ok(transaction)
    }

    /// Closes connections after orchestrator shutdown has joined all work.
    pub async fn close(self) {
        self.pool.close().await;
    }

    async fn tenant_transaction(
        &self,
        tenant: &str,
    ) -> Result<Transaction<'static, Postgres>, LedgerError> {
        let mut transaction = self.pool.begin().await?;
        sqlx::query("SELECT pg_catalog.set_config('app.tenant_id', $1, TRUE)")
            .bind(tenant)
            .execute(&mut *transaction)
            .await?;

        Ok(transaction)
    }

    async fn recover(
        transaction: &mut Transaction<'_, Postgres>,
        command: &ExecutionCommand,
        legacy_key: &str,
    ) -> Result<Claim, LedgerError> {
        let publication = command.publication();
        let row = sqlx::query(
            "SELECT status, attempt, retry_pending, result_wire, error,
                    CASE WHEN result_wire IS NULL THEN result END AS result
             FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND publication_revision = $3 AND command_id = $4
               AND correlation_id = $5 AND pipeline = $6 AND step = $7
               AND lease_token IS NOT NULL
               AND sink_admission_sha256 IS NOT DISTINCT FROM $8
               AND sink_payload_sha256 IS NOT DISTINCT FROM $9",
        )
        .bind(command.idempotency_key())
        .bind(publication.tenant_id())
        .bind(publication.revision_id())
        .bind(command.command_id().to_string())
        .bind(command.correlation_id().to_string())
        .bind(command.execution_identity())
        .bind(command.step())
        .bind(command.sink_admission_fingerprint())
        .bind(command.sink_payload_fingerprint())
        .fetch_optional(&mut **transaction)
        .await?;
        let Some(row) = row else {
            let conflicting: bool = sqlx::query_scalar(
                "SELECT EXISTS (
                     SELECT FROM public.pipeline_executions
                     WHERE tenant_id = $1 AND idempotency_key IN ($2, $3)
                 )",
            )
            .bind(publication.tenant_id())
            .bind(command.idempotency_key())
            .bind(legacy_key)
            .fetch_one(&mut **transaction)
            .await?;
            return Err(if conflicting {
                LedgerError::ScopeConflict
            } else {
                LedgerError::InvalidAttempt
            });
        };
        let attempt: i32 = row.try_get("attempt")?;
        if command.attempt() > attempt {
            return Err(LedgerError::InvalidAttempt);
        }

        match row.try_get::<&str, _>("status")? {
            "running" => Ok(Claim::InProgress),
            "completed" => {
                let result =
                    match row.try_get::<Option<&str>, _>("result_wire")? {
                        Some(wire) if wire.len() <= RESULT_WIRE_BYTES => {
                            serde_json::from_str(wire)
                                .map_err(|_| LedgerError::InvalidState)?
                        },
                        Some(_) => return Err(LedgerError::InvalidState),
                        None => row
                            .try_get::<Option<Value>, _>("result")?
                            .ok_or(LedgerError::InvalidState)?,
                    };
                command.verify_result(&result, attempt)?;
                Ok(Claim::Completed(result))
            },
            "failed" => {
                let error: Option<&str> = row.try_get("error")?;
                let error = error.ok_or(LedgerError::InvalidState)?;
                let diagnostic = serde_json::from_str(error)
                    .map_err(|_| LedgerError::InvalidState)?;
                let next_attempt = if row.try_get("retry_pending")? {
                    Some(
                        attempt
                            .checked_add(1)
                            .ok_or(LedgerError::InvalidState)?,
                    )
                } else {
                    None
                };
                Ok(Claim::Failed(PersistedFailure {
                    attempt,
                    next_attempt,
                    diagnostic,
                }))
            },
            _ => Err(LedgerError::InvalidState),
        }
    }
}

impl ExecutionLedger for PostgresExecutionLedger {
    async fn claim(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Claim, LedgerError> {
        let publication = command.publication();
        let mut transaction =
            self.tenant_transaction(publication.tenant_id()).await?;
        let token = Uuid::new_v4();
        let legacy_key = command.legacy_key();
        let acquired: Option<(Uuid, bool)> = sqlx::query_as(CLAIM)
            .bind(command.idempotency_key())
            .bind(command.command_id().to_string())
            .bind(command.correlation_id().to_string())
            .bind(publication.tenant_id())
            .bind(command.execution_identity())
            .bind(command.step())
            .bind(command.attempt())
            .bind(publication.revision_id())
            .bind(f64::from(self.lease_duration.seconds()))
            .bind(token)
            .bind(&legacy_key)
            .bind(command.sink_admission_fingerprint())
            .bind(command.sink_payload_fingerprint())
            .fetch_optional(&mut *transaction)
            .await?;
        let claim = match acquired {
            Some((token, sink_effect_committed)) => {
                Claim::Acquired(ExecutionLease {
                    command: command.clone(),
                    token,
                    sink_effect_committed,
                })
            },
            None => {
                Self::recover(&mut transaction, command, &legacy_key).await?
            },
        };
        transaction.commit().await?;

        Ok(claim)
    }

    async fn renew(&self, lease: &ExecutionLease) -> Result<(), LedgerError> {
        let command = lease.command();
        let mut transaction = self.effect_transaction(lease).await?;
        sqlx::query(
            "UPDATE public.pipeline_executions
             SET lease_expires_at = pg_catalog.clock_timestamp()
                    + pg_catalog.make_interval(secs => $3),
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(f64::from(self.lease_duration.seconds()))
        .execute(&mut *transaction)
        .await?;
        transaction.commit().await?;

        Ok(())
    }

    async fn sink_effect_committed(
        &self,
        lease: &ExecutionLease,
    ) -> Result<bool, LedgerError> {
        let command = lease.command();
        let mut transaction = self.effect_transaction(lease).await?;
        let committed = sqlx::query_scalar(
            "SELECT sink_effect_committed FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .fetch_one(&mut *transaction)
        .await?;
        transaction.commit().await?;

        Ok(committed)
    }

    async fn complete(
        &self,
        lease: ExecutionLease,
        result: &Value,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        command.verify_result(result, command.attempt())?;
        let wire = serde_json::to_string(result)
            .map_err(|_| LedgerError::InvalidResult)?;
        if wire.len() > RESULT_WIRE_BYTES {
            return Err(LedgerError::InvalidResult);
        }

        let mut transaction = self.effect_transaction(&lease).await?;
        sqlx::query(
            "UPDATE public.pipeline_executions
             SET status = 'completed', result_wire = $3,
                 result = ($3::text)::jsonb, error = NULL,
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(wire)
        .execute(&mut *transaction)
        .await?;
        transaction.commit().await?;

        Ok(())
    }

    async fn fail(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
        disposition: FailureDisposition,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        let retry = disposition == FailureDisposition::Retry;
        if retry && command.attempt().checked_add(1).is_none() {
            return Err(LedgerError::InvalidAttempt);
        }
        let mut transaction = self.effect_transaction(&lease).await?;
        let updated = sqlx::query(
            "UPDATE public.pipeline_executions
             SET status = 'failed', error = $3, retry_pending = $4,
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND NOT sink_effect_committed",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(diagnostic.wire_value().to_string())
        .bind(retry)
        .execute(&mut *transaction)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(LedgerError::SinkEffectCommitted);
        }
        transaction.commit().await?;

        Ok(())
    }

    async fn defer(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        let mut transaction = self.effect_transaction(&lease).await?;
        let updated = sqlx::query(
            "UPDATE public.pipeline_executions
             SET error = $3, lease_expires_at = pg_catalog.clock_timestamp(),
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND NOT sink_effect_committed",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(diagnostic.wire_value().to_string())
        .execute(&mut *transaction)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(LedgerError::SinkEffectCommitted);
        }
        transaction.commit().await?;

        Ok(())
    }
}

impl From<sqlx::Error> for LedgerError {
    fn from(_error: sqlx::Error) -> Self {
        Self::Storage
    }
}
