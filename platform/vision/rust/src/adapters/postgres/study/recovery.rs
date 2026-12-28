//! The worker may finish only a previously activated study. The host
//! keeps the journal frontier and a separate action permit through commit.

use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use uuid::Uuid;

use super::StudyExecution;
use crate::adapters::postgres::ledger;
use crate::admission::PipelineCommand;
use crate::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionLease, LeaseDuration,
    LedgerError, ResultWire, admission_fingerprint, has_transient_authority,
};
use crate::publication::StepKind;
use crate::{ResultCheckpoint, StagingAdmission};

/// One private operation on an existing transaction. No insert, provider
/// dispatch, compensation, status reset or change to the original effect.
pub struct StudyTransaction<'a> {
    conn: &'a mut PgConnection,
    command: &'a ExecutionCommand,
    record: &'a Map<String, Value>,
    receipt: Map<String, Value>,
}

impl StudyExecution<'_> {
    /// Reconcile the original claim with the actual worker input before use.
    /// The caller authenticates lineage and authorizes each operation.
    ///
    /// # Errors
    /// Refuses a stale anchor, payload substitution or a different attempt.
    pub async fn worker<'a>(
        &'a self,
        conn: &'a mut PgConnection,
        anchor: &[u8; 32],
        event: &'a PipelineCommand,
    ) -> Result<StudyTransaction<'a>, LedgerError> {
        let input = ExecutionCommand::new(
            event.identity().clone(),
            event.event_id(),
            event.correlation_id(),
            event.step_id(),
            event.attempt(),
        )?
        .with_sink_lookup_payload(event.payload())?;
        if event.step_kind() != StepKind::Causal ||
            !same_input(self.command, &input)
        {
            return Err(LedgerError::ScopeConflict);
        }
        let record = event
            .payload()
            .get("record")
            .and_then(Value::as_object)
            .ok_or(LedgerError::InvalidCommand)?;
        self.verify(conn, anchor).await?;
        Ok(StudyTransaction {
            conn,
            command: self.command,
            record,
            receipt: Map::from_iter([
                ("status".into(), json!("success")),
                ("cache_key".into(), json!(hex::encode(self.cache))),
            ]),
        })
    }
}

fn same_input(original: &ExecutionCommand, actual: &ExecutionCommand) -> bool {
    original.idempotency_key() == actual.idempotency_key() &&
        original.correlation_id() == actual.correlation_id() &&
        original.attempt() == actual.attempt() &&
        original.sink_payload_fingerprint() ==
            actual.sink_payload_fingerprint()
}

impl StudyTransaction<'_> {
    fn check(&self, command: &ExecutionCommand) -> Result<(), LedgerError> {
        if !same_input(self.command, command) ||
            self.command.sink_admission_fingerprint() !=
                command.sink_admission_fingerprint()
        {
            return Err(LedgerError::ScopeConflict);
        }
        Ok(())
    }

    fn result(&self, wire: &ResultWire) -> Result<(), LedgerError> {
        let body = wire.decode()?;
        self.command.verify_result(&body, self.command.attempt())?;
        let output = body
            .get("output")
            .and_then(Value::as_object)
            .ok_or(LedgerError::InvalidResult)?;
        if has_transient_authority(&body) ||
            output.len() != 2 ||
            output.get("record").and_then(Value::as_object) !=
                Some(self.record) ||
            output.get("data").and_then(Value::as_object) !=
                Some(&self.receipt)
        {
            return Err(LedgerError::InvalidResult);
        }
        Ok(())
    }

    async fn fence(
        &mut self,
        lease: &ExecutionLease,
    ) -> Result<(), LedgerError> {
        self.check(lease.command())?;
        if !lease.sink_effect_was_committed() {
            return Err(LedgerError::LeaseLost);
        }
        ledger::lock_fence(self.conn, lease).await
    }

    /// Check the exact input even when the incoming lookup lacks admission.
    ///
    /// # Errors
    /// Rejects inconsistent inputs, credentials and result projections.
    pub async fn completed(
        &mut self,
        lookup: &ExecutionCommand,
    ) -> Result<Option<CompletedResult>, LedgerError> {
        if !same_input(self.command, lookup) ||
            lookup.sink_admission_fingerprint().is_some() &&
                self.check(lookup).is_err()
        {
            return Err(LedgerError::ScopeConflict);
        }
        let Some(row) =
            ledger::load_completed(self.conn, self.command).await?
        else {
            return Ok(None);
        };
        let completed = ledger::decode_completed(self.command, &row)?;
        self.result(completed.wire())?;
        completed.checkpoint().ok_or(LedgerError::InvalidState)?;
        Ok(Some(completed))
    }

    /// Require the exact checkpointed worker body before acknowledging
    /// an observed result. No publication is performed by this adapter.
    ///
    /// # Errors
    /// Rejects a missing completion or any difference in the event.
    pub async fn verify_result(
        &mut self,
        body: &Value,
    ) -> Result<(), LedgerError> {
        let completed = self
            .completed(self.command)
            .await?
            .ok_or(LedgerError::InvalidState)?;
        if completed.wire().decode()? != *body {
            return Err(LedgerError::InvalidResult);
        }
        Ok(())
    }

    /// Transfer an expired running attempt without an upsert.
    ///
    /// # Errors
    /// Refuses a rotated admission or any missing effect.
    pub async fn reclaim(
        &mut self,
        command: &ExecutionCommand,
        duration: LeaseDuration,
    ) -> Result<Claim, LedgerError> {
        self.check(command)?;
        if let Some(done) = self.completed(command).await? {
            return Ok(Claim::Completed(done));
        }
        let token = Uuid::new_v4();
        let updated = sqlx::query(
            "UPDATE public.pipeline_executions
          SET lease_token=$3,lease_expires_at=pg_catalog.clock_timestamp()
              + pg_catalog.make_interval(secs=>$4), updated_at=pg_catalog.clock_timestamp()
          WHERE tenant_id=$1 AND idempotency_key=$2 AND status='running'
            AND lease_expires_at<=pg_catalog.clock_timestamp()
            AND study_anchor IS NOT NULL AND sink_effect_committed",
        )
        .bind(command.publication().tenant_id())
        .bind(command.idempotency_key())
        .bind(token)
        .bind(f64::from(duration.seconds()))
        .execute(&mut *self.conn)
        .await?;
        if updated.rows_affected() == 0 {
            return Ok(Claim::InProgress);
        }
        Ok(Claim::Acquired(ExecutionLease {
            command: command.clone(),
            token: token.into(),
            sink_effect_committed: true,
        }))
    }

    /// Extend the current exclusive claim.
    ///
    /// # Errors
    /// Fails on stale ownership or a scope mismatch.
    pub async fn renew(
        &mut self,
        lease: &ExecutionLease,
        duration: LeaseDuration,
    ) -> Result<(), LedgerError> {
        self.fence(lease).await?;
        ledger::renew_token(self.conn, self.command, duration).await
    }

    /// Recover the closed projection already checked against the marker.
    ///
    /// # Errors
    /// Refuses stale or mismatched leases.
    pub async fn receipt(
        mut self,
        lease: &ExecutionLease,
    ) -> Result<Map<String, Value>, LedgerError> {
        self.fence(lease).await?;
        Ok(self.receipt)
    }

    fn admission(
        &self,
        admission: &StagingAdmission<'_>,
    ) -> Result<[u8; 32], LedgerError> {
        let hash = admission_fingerprint(admission.as_str())?;
        if Some(hash.as_slice()) != self.command.sink_admission_fingerprint() {
            return Err(LedgerError::ScopeConflict);
        }
        Ok(hash)
    }

    /// Stage the worker wire before requesting a checkpoint.
    ///
    /// # Errors
    /// Refuses a replaced record, receipt, admission or prior stage.
    pub async fn stage(
        &mut self,
        lease: &ExecutionLease,
        wire: &ResultWire,
        admission: &StagingAdmission<'_>,
    ) -> Result<(), LedgerError> {
        self.fence(lease).await?;
        self.result(wire)?;
        let hash = self.admission(admission)?;
        ledger::store_stage(self.conn, self.command, wire, hash).await
    }

    /// Recover identical bytes after a checkpoint timeout.
    ///
    /// # Errors
    /// Fails without the original admission and a live claim.
    pub async fn prepared(
        &mut self,
        lease: &ExecutionLease,
        admission: &StagingAdmission<'_>,
    ) -> Result<Option<ResultWire>, LedgerError> {
        self.fence(lease).await?;
        self.admission(admission)?;
        self.load().await
    }

    async fn load(&mut self) -> Result<Option<ResultWire>, LedgerError> {
        let Some((raw, hash, native)) =
            ledger::load_stage(self.conn, self.command).await?
        else {
            return Ok(None);
        };
        if native ||
            Some(hash.as_slice()) !=
                self.command.sink_admission_fingerprint()
        {
            return Err(LedgerError::InvalidState);
        }
        let wire = ResultWire::from_stored(raw)?;
        self.result(&wire)?;
        Ok(Some(wire))
    }

    /// Seal exactly the prepared bytes after the worker obtains a checkpoint.
    ///
    /// # Errors
    /// Refuses a missing stage, substituted bytes or a stale lease.
    pub async fn complete(
        &mut self,
        lease: &ExecutionLease,
        wire: &ResultWire,
        checkpoint: &ResultCheckpoint,
    ) -> Result<(), LedgerError> {
        self.fence(lease).await?;
        let staged = self.load().await?.ok_or(LedgerError::InvalidState)?;
        if staged.as_str() != wire.as_str() {
            return Err(LedgerError::ScopeConflict);
        }
        ledger::store_completion(
            self.conn,
            self.command,
            wire,
            checkpoint,
            None,
            None,
        )
        .await
    }
}
