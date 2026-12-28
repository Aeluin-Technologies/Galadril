//! PostgreSQL ownership adapter with transaction-local tenant isolation.

use std::num::NonZeroU32;

use serde_json::{Map, Value};
use sqlx::postgres::{PgPoolOptions, PgRow};
use sqlx::{PgPool, Postgres, Row, Transaction};
use uuid::Uuid;

use crate::execution_repository::IdentityResolution;
pub use crate::identity_ownership::IDENTITY_OWNERSHIP_SCHEMA_SQL;
use crate::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionDiagnostic,
    ExecutionLease, ExecutionLedger, FailureDisposition, LeaseDuration,
    LedgerError, NativeAuthorization, NativeRecoveryCandidate,
    PersistedFailure, PreparedNativeRecovery, PreparedNativeResult,
    ResultWire, VerifiedNativeInput, VerifiedNativeRecovery,
    admission_fingerprint, has_transient_authority,
};
use crate::{ResultCheckpoint, StagingAdmission, identity_ownership};

/// Idempotent schema provisioned by Vision before creating the runtime pool.
pub const EXECUTION_SCHEMA_SQL: &str = include_str!(
    "../../../../src/galadril_vision/connectors/postgres/sql/005_execution_lease_fence.sql"
);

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

/// Refusal to open the ledger under the configured PostgreSQL role and schema.
#[derive(Debug, thiserror::Error)]
pub enum PostgresLedgerStartupError {
    /// A database role cannot satisfy the table's row security policy.
    #[error("execution ledger requires an RLS subject")]
    UnsafeDatabaseRole,
    /// The native recovery column is missing, invalid or unavailable.
    #[error("native execution recovery schema is missing or inaccessible")]
    NativeRecoverySchemaUnprovisioned,
    /// LI-ESKG catalogue, RLS or ownership migration is missing or unsafe.
    #[error("identity ownership schema is missing or unsafe")]
    IdentitySchemaUnprovisioned,
    /// The connection or startup verification could not complete.
    #[error("execution ledger startup database operation failed")]
    Storage,
}

impl From<sqlx::Error> for PostgresLedgerStartupError {
    fn from(_: sqlx::Error) -> Self {
        Self::Storage
    }
}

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
    ) -> Result<Self, PostgresLedgerStartupError> {
        let pool = PgPoolOptions::new()
            .max_connections(max_connections.get())
            .connect(database_url)
            .await?;
        let (enforces_rls, has_native_recovery): (bool, bool) = sqlx::query_as(
            "SELECT pg_catalog.row_security_active(ledger.relation),
                    EXISTS (
                        SELECT FROM pg_catalog.pg_attribute AS attribute
                        WHERE attribute.attrelid = ledger.relation
                          AND attribute.attname = 'prepared_native_authorization'
                          AND attribute.atttypid = 'pg_catalog.text'::regtype
                          AND attribute.attnum > 0 AND NOT attribute.attisdropped
                          AND pg_catalog.has_column_privilege(
                              attribute.attrelid, attribute.attnum, 'SELECT')
                          AND pg_catalog.has_column_privilege(
                              attribute.attrelid, attribute.attnum, 'UPDATE')
                    )
             FROM (VALUES ('public.pipeline_executions'::regclass)) AS ledger(relation)",
        )
        .fetch_one(&pool)
        .await?;
        if !enforces_rls {
            return Err(PostgresLedgerStartupError::UnsafeDatabaseRole);
        }
        if !has_native_recovery {
            return Err(
                PostgresLedgerStartupError::NativeRecoverySchemaUnprovisioned,
            );
        }

        Ok(Self {
            pool,
            lease_duration,
        })
    }

    /// Verifies the provisioned tenant catalogue and identity journal on
    /// startup.
    ///
    /// Call before consuming the first fenced identity-resolution delivery.
    /// Schema migration remains an operator-owned operation.
    ///
    /// # Errors
    ///
    /// Fails if tenant isolation, signed catalogue revisions or ownership
    /// fencing are unavailable to the runtime database role.
    pub async fn verify_identity_ownership_schema(
        &self,
    ) -> Result<(), PostgresLedgerStartupError> {
        identity_ownership::verify_schema(&self.pool).await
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
        lock_fence(&mut transaction, lease).await?;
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

    async fn write_completed(
        &self,
        lease: ExecutionLease,
        result: &ResultWire,
        checkpoint: &ResultCheckpoint,
        evidence: Option<&VerifiedNativeInput>,
        recovery: Option<(&VerifiedNativeRecovery, &NativeAuthorization)>,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        if let Some(evidence) = evidence {
            evidence.check(command)?;
        }
        if let Some((scope, _)) = recovery {
            scope.check(command)?;
        }
        let body = result.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidResult);
        }

        let mut transaction = self.effect_transaction(&lease).await?;
        store_completion(
            &mut transaction,
            command,
            result,
            checkpoint,
            evidence,
            recovery,
        )
        .await?;
        transaction.commit().await?;
        Ok(())
    }

    async fn write_native_stage(
        &self,
        lease: &ExecutionLease,
        result: &ResultWire,
        evidence: &VerifiedNativeInput,
        authorization: Option<&NativeAuthorization>,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        evidence.check(command)?;
        let body = result.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidResult);
        }

        let mut transaction = self.effect_transaction(lease).await?;
        let updated = sqlx::query(
            "UPDATE public.pipeline_executions
             SET prepared_result_wire = $3, prepared_admission_sha256 = $4,
                 prepared_native_input_sha256 = $5, prepared_native_capability = $6,
                 prepared_native_authorization = $7
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND NOT sink_effect_committed
               AND sink_admission_sha256 IS NULL AND sink_payload_sha256 IS NULL
               AND (prepared_result_wire IS NULL OR (
                   prepared_result_wire = $3 AND prepared_admission_sha256 = $4
                   AND prepared_native_input_sha256 = $5 AND prepared_native_capability = $6
                   AND prepared_native_authorization IS NOT DISTINCT FROM $7
               ))",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(result.as_str())
        .bind(evidence.admission_digest())
        .bind(evidence.input_digest())
        .bind(evidence.capability())
        .bind(authorization.map(NativeAuthorization::as_str))
        .execute(&mut *transaction)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(LedgerError::ScopeConflict);
        }
        transaction.commit().await?;

        Ok(())
    }

    async fn recover(
        transaction: &mut Transaction<'_, Postgres>,
        command: &ExecutionCommand,
        legacy_key: &str,
    ) -> Result<Claim, LedgerError> {
        let publication = command.publication();
        let row = sqlx::query(
            "SELECT status, attempt, retry_pending, result_wire, result_checkpoint, error,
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
                decode_completed(command, &row).map(Claim::Completed)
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

pub(super) fn decode_completed(
    command: &ExecutionCommand,
    row: &PgRow,
) -> Result<CompletedResult, LedgerError> {
    let attempt: i32 = row.try_get("attempt")?;
    if command.attempt() > attempt {
        return Err(LedgerError::InvalidAttempt);
    }

    let checkpoint: Option<String> = row.try_get("result_checkpoint")?;
    let (result, wire) =
        match row.try_get::<Option<String>, _>("result_wire")? {
            Some(raw) => {
                let wire = ResultWire::from_stored(raw)?;
                (wire.decode()?, wire)
            },
            None if checkpoint.is_none() => {
                let result = row
                    .try_get::<Option<Value>, _>("result")?
                    .ok_or(LedgerError::InvalidState)?;
                let raw = serde_json::to_string(&result)
                    .map_err(|_| LedgerError::InvalidState)?;
                (result, ResultWire::from_stored(raw)?)
            },
            None => return Err(LedgerError::InvalidState),
        };
    if checkpoint.is_some() && has_transient_authority(&result) {
        return Err(LedgerError::InvalidState);
    }
    command.verify_result(&result, attempt)?;
    CompletedResult::new(wire, checkpoint)
}

impl IdentityResolution for PostgresExecutionLedger {
    async fn identity_output(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Option<Map<String, Value>>, LedgerError> {
        let mut transaction = self.effect_transaction(lease).await?;
        let output = identity_ownership::recover_result(
            &mut transaction,
            lease.command(),
        )
        .await?;
        transaction.commit().await?;

        Ok(output)
    }
}

impl ExecutionLedger for PostgresExecutionLedger {
    async fn lookup_completed(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Option<CompletedResult>, LedgerError> {
        let publication = command.publication();
        let mut transaction =
            self.tenant_transaction(publication.tenant_id()).await?;
        let row = load_completed(&mut transaction, command).await?;
        transaction.commit().await?;
        row.as_ref()
            .map(|row| decode_completed(command, row))
            .transpose()
    }

    async fn claim_execution(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Claim, LedgerError> {
        if !command.can_claim() {
            return Err(LedgerError::InvalidCommand);
        }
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
                    token: token.into(),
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
        renew_token(&mut transaction, command, self.lease_duration).await?;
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

    async fn effect_result(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Option<Map<String, Value>>, LedgerError> {
        let command = lease.command();
        let mut transaction = self.effect_transaction(lease).await?;
        let result: Option<Value> = sqlx::query_scalar(
            "SELECT effect_result FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .fetch_one(&mut *transaction)
        .await?;
        transaction.commit().await?;
        match result {
            Some(Value::Object(result)) => Ok(Some(result)),
            None => Ok(None),
            Some(_) => Err(LedgerError::InvalidState),
        }
    }

    async fn stage_completion(
        &self,
        lease: &ExecutionLease,
        result: &ResultWire,
        admission: &StagingAdmission<'_>,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        let hash = admission_fingerprint(admission.as_str())?;
        if command
            .sink_admission_fingerprint()
            .is_some_and(|expected| expected != hash)
        {
            return Err(LedgerError::ScopeConflict);
        }
        let body = result.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidResult);
        }

        let mut transaction = self.effect_transaction(lease).await?;
        store_stage(&mut transaction, command, result, hash).await?;
        transaction.commit().await?;
        Ok(())
    }

    async fn prepared_completion(
        &self,
        lease: &ExecutionLease,
        admission: &StagingAdmission<'_>,
    ) -> Result<Option<ResultWire>, LedgerError> {
        let command = lease.command();
        let hash = admission_fingerprint(admission.as_str())?;
        let mut transaction = self.effect_transaction(lease).await?;
        let row = load_stage(&mut transaction, command).await?;
        transaction.commit().await?;

        let Some((raw, original_admission, native)) = row else {
            return Ok(None);
        };
        if native || original_admission != hash {
            return Err(LedgerError::ScopeConflict);
        }
        let wire = ResultWire::from_stored(raw)?;
        let body = wire.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidState);
        }
        Ok(Some(wire))
    }

    async fn stage_native_completion(
        &self,
        lease: &ExecutionLease,
        result: &ResultWire,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        self.write_native_stage(lease, result, evidence, None).await
    }

    async fn stage_native_recovery(
        &self,
        lease: &ExecutionLease,
        candidate: &PreparedNativeRecovery,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        self.write_native_stage(
            lease,
            candidate.wire(),
            evidence,
            Some(candidate.authorization()),
        )
        .await
    }

    async fn prepared_native_completion(
        &self,
        lease: &ExecutionLease,
        evidence: &VerifiedNativeInput,
    ) -> Result<Option<PreparedNativeResult>, LedgerError> {
        let command = lease.command();
        evidence.check(command)?;
        let mut transaction = self.effect_transaction(lease).await?;
        let row = sqlx::query(
            "SELECT sink_effect_committed,
                    prepared_result_wire IS NOT NULL AS has_candidate,
                    CASE WHEN NOT sink_effect_committed
                              AND prepared_native_input_sha256 = $3
                              AND prepared_native_capability = $4
                              AND prepared_admission_sha256 = $5
                              AND prepared_native_authorization IS NULL
                         THEN prepared_result_wire END AS authorized_wire
             FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(evidence.input_digest())
        .bind(evidence.capability())
        .bind(evidence.admission_digest())
        .fetch_one(&mut *transaction)
        .await?;
        transaction.commit().await?;

        if row.try_get("sink_effect_committed")? {
            return Err(LedgerError::ScopeConflict);
        }
        if !row.try_get::<bool, _>("has_candidate")? {
            return Ok(None);
        }
        let raw = row
            .try_get::<Option<String>, _>("authorized_wire")?
            .ok_or(LedgerError::ScopeConflict)?;
        let wire = ResultWire::from_stored(raw)?;
        let body = wire.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidState);
        }
        Ok(Some(PreparedNativeResult::new(wire, true)))
    }

    async fn prepared_native_recovery(
        &self,
        lease: &ExecutionLease,
        scope: &VerifiedNativeRecovery,
    ) -> Result<NativeRecoveryCandidate, LedgerError> {
        let command = lease.command();
        scope.check(command)?;
        let mut transaction = self.effect_transaction(lease).await?;
        let row = sqlx::query(
            "SELECT sink_effect_committed,
                    prepared_result_wire IS NOT NULL AS has_candidate,
                    prepared_native_input_sha256 IS NOT NULL AS input_bound,
                    prepared_native_authorization IS NOT NULL AS has_proof,
                    CASE WHEN matches THEN prepared_result_wire END AS wire,
                    CASE WHEN matches THEN prepared_native_authorization END AS authorization
             FROM public.pipeline_executions
             CROSS JOIN LATERAL (VALUES (
                 NOT sink_effect_committed AND prepared_native_authorization IS NOT NULL
                 AND prepared_native_input_sha256 = $3 AND prepared_native_capability = $4
             )) AS verified_scope(matches)
             WHERE idempotency_key = $1 AND tenant_id = $2",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(scope.input_digest())
        .bind(scope.capability())
        .fetch_one(&mut *transaction)
        .await?;
        transaction.commit().await?;
        if row.try_get("sink_effect_committed")? {
            return Err(LedgerError::ScopeConflict);
        }
        if !row.try_get::<bool, _>("has_candidate")? {
            return Ok(NativeRecoveryCandidate::Missing);
        }
        if !row.try_get::<bool, _>("has_proof")? {
            return Ok(NativeRecoveryCandidate::Legacy {
                input_bound: row.try_get("input_bound")?,
            });
        }
        let wire = ResultWire::from_stored(
            row.try_get::<Option<String>, _>("wire")?
                .ok_or(LedgerError::ScopeConflict)?,
        )?;
        let authorization =
            NativeAuthorization::parse(row.try_get("authorization")?)?;
        let body = wire.decode()?;
        command.verify_result(&body, command.attempt())?;
        if has_transient_authority(&body) {
            return Err(LedgerError::InvalidState);
        }
        Ok(NativeRecoveryCandidate::Authorized(
            PreparedNativeRecovery {
                wire,
                authorization,
            },
        ))
    }

    async fn complete_native_recovery(
        &self,
        lease: ExecutionLease,
        candidate: &PreparedNativeRecovery,
        checkpoint: &ResultCheckpoint,
        scope: &VerifiedNativeRecovery,
    ) -> Result<(), LedgerError> {
        self.write_completed(
            lease,
            candidate.wire(),
            checkpoint,
            None,
            Some((scope, candidate.authorization())),
        )
        .await
    }

    async fn complete_native(
        &self,
        lease: ExecutionLease,
        result: &ResultWire,
        checkpoint: &ResultCheckpoint,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        self.write_completed(lease, result, checkpoint, Some(evidence), None)
            .await
    }

    async fn complete(
        &self,
        lease: ExecutionLease,
        result: &ResultWire,
        checkpoint: &ResultCheckpoint,
    ) -> Result<(), LedgerError> {
        self.write_completed(lease, result, checkpoint, None, None)
            .await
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

    async fn fail_committed_causal(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        let command = lease.command();
        let mut transaction = self.effect_transaction(&lease).await?;
        let updated = sqlx::query(
            r#"UPDATE public.pipeline_executions
               SET status = 'failed', error = $3, retry_pending = FALSE,
                   updated_at = pg_catalog.clock_timestamp()
               WHERE idempotency_key = $1 AND tenant_id = $2
                 AND sink_effect_committed
                 AND prepared_result_wire IS NULL
                 AND effect_result - 'cache_key' = '{"status":"failed"}'::jsonb
                 AND pg_catalog.jsonb_typeof(effect_result -> 'cache_key') = 'string'
                 AND effect_result ->> 'cache_key' ~ '^[0-9a-f]{64}$'"#,
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(diagnostic.wire_value().to_string())
        .execute(&mut *transaction)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(LedgerError::InvalidState);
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

pub(super) async fn lock_fence(
    conn: &mut sqlx::PgConnection,
    lease: &ExecutionLease,
) -> Result<(), LedgerError> {
    let command = lease.command();
    let tenant = command.publication().tenant_id();
    let authorized: bool = sqlx::query_scalar(
        "SELECT public.vision_lock_execution_fence($1, $2, $3, $4, $5)",
    )
    .bind(command.idempotency_key())
    .bind(lease.dispatch_token())
    .bind(tenant)
    .bind(command.publication().revision_id())
    .bind(command.attempt())
    .fetch_one(conn)
    .await?;
    if !authorized {
        return Err(LedgerError::LeaseLost);
    }
    Ok(())
}

pub(super) async fn store_completion(
    conn: &mut sqlx::PgConnection,
    command: &ExecutionCommand,
    result: &ResultWire,
    checkpoint: &ResultCheckpoint,
    evidence: Option<&VerifiedNativeInput>,
    recovery: Option<(&VerifiedNativeRecovery, &NativeAuthorization)>,
) -> Result<(), LedgerError> {
    let updated = sqlx::query(
            "UPDATE public.pipeline_executions
             SET status = 'completed', result_wire = $3, result_checkpoint = $4,
                 result = ($3::text)::jsonb, error = NULL,
                 prepared_result_wire = NULL, prepared_admission_sha256 = NULL,
                 prepared_native_input_sha256 = NULL, prepared_native_capability = NULL,
                 prepared_native_authorization = NULL,
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2 AND (
                 ($5::bytea IS NULL AND prepared_native_input_sha256 IS NULL
                   AND (prepared_result_wire IS NULL OR prepared_result_wire = $3))
                 OR (prepared_native_input_sha256 = $5
                   AND prepared_native_capability = $6 AND prepared_result_wire = $3
                   AND ((prepared_native_authorization IS NULL
                         AND $8::text IS NULL AND prepared_admission_sha256 = $7)
                        OR prepared_native_authorization = $8)
                   AND NOT sink_effect_committed)
             )",
        )
        .bind(command.idempotency_key())
        .bind(command.publication().tenant_id())
        .bind(result.as_str())
        .bind(checkpoint.as_str())
        .bind(evidence.map(VerifiedNativeInput::input_digest)
            .or_else(|| recovery.map(|(scope, _)| scope.input_digest())))
        .bind(evidence.map(VerifiedNativeInput::capability)
            .or_else(|| recovery.map(|(scope, _)| scope.capability())))
        .bind(evidence.map(VerifiedNativeInput::admission_digest))
        .bind(recovery.map(|(_, proof)| proof.as_str()))
        .execute(conn)
        .await?;
    if updated.rows_affected() != 1 {
        return Err(LedgerError::ScopeConflict);
    }
    Ok(())
}

pub(super) async fn renew_token(
    conn: &mut sqlx::PgConnection,
    command: &ExecutionCommand,
    duration: LeaseDuration,
) -> Result<(), LedgerError> {
    sqlx::query(
        "UPDATE public.pipeline_executions
             SET lease_expires_at = pg_catalog.clock_timestamp()
                    + pg_catalog.make_interval(secs => $3),
                 updated_at = pg_catalog.clock_timestamp()
             WHERE idempotency_key = $1 AND tenant_id = $2",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .bind(f64::from(duration.seconds()))
    .execute(conn)
    .await?;
    Ok(())
}

pub(super) async fn store_stage(
    conn: &mut sqlx::PgConnection,
    command: &ExecutionCommand,
    result: &ResultWire,
    hash: [u8; 32],
) -> Result<(), LedgerError> {
    let updated = sqlx::query(
        "UPDATE public.pipeline_executions
             SET prepared_result_wire = $3, prepared_admission_sha256 = $4
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND prepared_native_input_sha256 IS NULL
               AND (prepared_result_wire IS NULL OR (
                   prepared_result_wire = $3 AND prepared_admission_sha256 = $4
               ))",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .bind(result.as_str())
    .bind(hash.as_slice())
    .execute(conn)
    .await?;
    if updated.rows_affected() != 1 {
        return Err(LedgerError::ScopeConflict);
    }
    Ok(())
}

pub(super) async fn load_stage(
    conn: &mut sqlx::PgConnection,
    command: &ExecutionCommand,
) -> Result<Option<(String, Vec<u8>, bool)>, LedgerError> {
    let row: Option<(String, Vec<u8>, bool)> = sqlx::query_as(
        "SELECT prepared_result_wire, prepared_admission_sha256,
                    prepared_native_input_sha256 IS NOT NULL
             FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND prepared_result_wire IS NOT NULL",
    )
    .bind(command.idempotency_key())
    .bind(command.publication().tenant_id())
    .fetch_optional(conn)
    .await?;
    Ok(row)
}

pub(super) async fn load_completed(
    conn: &mut sqlx::PgConnection,
    command: &ExecutionCommand,
) -> Result<Option<PgRow>, LedgerError> {
    let publication = command.publication();
    let row = sqlx::query(
        "SELECT attempt, result_wire, result_checkpoint,
                    CASE WHEN result_wire IS NULL THEN result END AS result
             FROM public.pipeline_executions
             WHERE idempotency_key = $1 AND tenant_id = $2
               AND publication_revision = $3 AND command_id = $4
               AND correlation_id = $5 AND pipeline = $6 AND step = $7
               AND sink_payload_sha256 IS NOT DISTINCT FROM $8
               AND lease_token IS NOT NULL AND status = 'completed'",
    )
    .bind(command.idempotency_key())
    .bind(publication.tenant_id())
    .bind(publication.revision_id())
    .bind(command.command_id().to_string())
    .bind(command.correlation_id().to_string())
    .bind(command.execution_identity())
    .bind(command.step())
    .bind(command.sink_payload_fingerprint())
    .fetch_optional(conn)
    .await?;
    Ok(row)
}
