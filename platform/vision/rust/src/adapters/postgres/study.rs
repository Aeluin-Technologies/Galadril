//! Vision's private side of a journal-owned study transaction.
//!
//! Every call requires the same trusted host, admission and connection.
//! The journal owns the transaction and the historical and current permits.
//! A successful marker is a private recovery record, never a release grant.

use sha2::{Digest, Sha256};
use sqlx::{Connection, PgConnection};

use crate::ledger::{ExecutionCommand, ExecutionLease, LedgerError};

mod recovery;
pub use recovery::StudyTransaction;

/// Stable execution identity with an admitted sink scope and output key.
/// A renewed lease may have a different token without changing the request.
pub struct StudyExecution<'a> {
    command: &'a ExecutionCommand,
    admission: &'a [u8],
    payload: &'a [u8],
    cache: [u8; 32],
}

impl<'a> StudyExecution<'a> {
    /// Bind the owner-computed cache key to the original admitted command.
    ///
    /// # Errors
    /// Lookup-only commands cannot stand in for the original admission.
    pub fn new(
        command: &'a ExecutionCommand,
        cache: [u8; 32],
    ) -> Result<Self, LedgerError> {
        Ok(Self {
            command,
            admission: command
                .sink_admission_fingerprint()
                .ok_or(LedgerError::InvalidCommand)?,
            payload: command
                .sink_payload_fingerprint()
                .ok_or(LedgerError::InvalidCommand)?,
            cache,
        })
    }

    /// Commitment for the journal request. The ledger key already encodes
    /// tenant, pipeline, revision, command UUID and step. All remaining
    /// suffixes have fixed length. Attempt and token are live capabilities.
    pub fn request(&self) -> String {
        let mut hash = Sha256::new();
        hash.update(b"vision.study.execution.v1");
        hash.update(self.command.idempotency_key().as_bytes());
        hash.update(self.command.correlation_id().as_bytes());
        hash.update(self.admission);
        hash.update(self.payload);
        hash.update(self.cache);
        hex::encode(hash.finalize())
    }

    async fn lock(
        &self,
        conn: &mut PgConnection,
        anchor: Option<&[u8; 32]>,
    ) -> Result<(), LedgerError> {
        if !conn.is_in_transaction() {
            return Err(LedgerError::InvalidState);
        }
        let c = self.command;
        let exact: bool = sqlx::query_scalar(
            "SELECT EXISTS (
                 SELECT FROM pg_catalog.pg_class WHERE oid = e.tableoid
                   AND relpersistence='p' AND relrowsecurity AND relforcerowsecurity
                   AND pg_catalog.row_security_active(oid)
                   AND EXISTS (
                       SELECT FROM pg_catalog.pg_policy
                       WHERE polrelid=e.tableoid AND polname='study_execution_scope'
                         AND NOT polpermissive AND polcmd='*'
                   )
                   AND EXISTS (
                       SELECT FROM pg_catalog.pg_trigger
                       WHERE tgrelid=e.tableoid AND tgname='preserve_study_binding'
                         AND tgenabled IN ('O','A')
                         AND tgfoid='public.vision_preserve_study_binding()'::regprocedure
                   )
             ) AND CASE WHEN $10::bytea IS NULL THEN
                 status='running' AND result IS NULL
                 AND prepared_result_wire IS NULL AND
                 NOT sink_effect_committed AND effect_marker_xid IS NULL
                 AND effect_result IS NULL AND study_anchor IS NULL
                 AND study_domain IS NULL
             ELSE
                 status IN ('running','completed') AND
                 sink_effect_committed AND effect_marker_xid IS NOT NULL
                 AND study_domain=current_setting('app.eskg_domain')
                 AND study_anchor=$10 AND effect_result=jsonb_build_object(
                     'status','success','cache_key',encode($11,'hex'))
             END
             FROM public.pipeline_executions e
             WHERE idempotency_key=$1 AND tenant_id=$2 AND publication_revision=$3
               AND command_id=$4 AND correlation_id=$5 AND pipeline=$6 AND step=$7
               AND sink_admission_sha256=$8 AND sink_payload_sha256=$9
               AND attempt=$12
               AND NOT retry_pending
             FOR UPDATE",
        )
        .bind(c.idempotency_key())
        .bind(c.publication().tenant_id())
        .bind(c.publication().revision_id())
        .bind(c.command_id().to_string())
        .bind(c.correlation_id().to_string())
        .bind(c.execution_identity())
        .bind(c.step())
        .bind(self.admission)
        .bind(self.payload)
        .bind(anchor.map(<[u8; 32]>::as_slice))
        .bind(self.cache.as_slice())
        .bind(c.attempt())
        .fetch_one(conn).await?;
        exact.then_some(()).ok_or(LedgerError::ScopeConflict)
    }

    fn check(&self, lease: &ExecutionLease) -> Result<(), LedgerError> {
        if lease.sink_effect_was_committed() ||
            self.command.attempt() != lease.command().attempt() ||
            StudyExecution::new(lease.command(), self.cache)?.request() !=
                self.request()
        {
            return Err(LedgerError::LeaseLost);
        }
        Ok(())
    }

    /// Lock the exact claim and stage the unique marker before publication.
    ///
    /// # Errors
    /// Reject mismatched claims, stale leases and existing effects. Roll
    /// back the entire journal transaction on any error or cancellation.
    pub async fn stage(
        &self,
        conn: &mut PgConnection,
        lease: &ExecutionLease,
    ) -> Result<(), LedgerError> {
        self.check(lease)?;
        self.lock(conn, None).await?;
        let c = self.command;
        let staged: bool = sqlx::query_scalar(
            "SELECT public.vision_begin_sink_effect($1,$2,$3,$4,$5,$6)",
        )
        .bind(c.idempotency_key())
        .bind(lease.dispatch_token())
        .bind(c.publication().tenant_id())
        .bind(c.publication().revision_id())
        .bind(c.attempt())
        .bind(self.admission)
        .fetch_one(conn)
        .await?;
        staged.then_some(()).ok_or(LedgerError::LeaseLost)
    }

    /// Attach the exact activation anchor and existing worker receipt.
    ///
    /// # Errors
    /// Requires this transaction's marker and a live lease through the last
    /// fence check. The owner must still revalidate rights before commit.
    pub async fn seal(
        &self,
        conn: &mut PgConnection,
        lease: &ExecutionLease,
        anchor: &[u8; 32],
    ) -> Result<(), LedgerError> {
        self.check(lease)?;
        let c = self.command;
        let recorded: bool = sqlx::query_scalar(
            "SELECT public.vision_record_effect_result($1,$2,$3,$4,$5,$6,
               jsonb_build_object('status','success','cache_key',encode($7,'hex')))",
        )
        .bind(c.idempotency_key())
        .bind(lease.dispatch_token())
        .bind(c.publication().tenant_id())
        .bind(c.publication().revision_id())
        .bind(c.attempt())
        .bind(self.admission)
        .bind(self.cache.as_slice())
        .fetch_one(&mut *conn).await?;
        if !recorded {
            return Err(LedgerError::LeaseLost);
        }
        let updated = sqlx::query(
            "UPDATE public.pipeline_executions
             SET study_anchor=$3, study_domain=current_setting('app.eskg_domain')
             WHERE idempotency_key=$1 AND tenant_id=$2 AND study_anchor IS NULL
               AND study_domain IS NULL
               AND effect_marker_xid=pg_catalog.pg_current_xact_id()",
        )
        .bind(c.idempotency_key())
        .bind(c.publication().tenant_id())
        .bind(anchor.as_slice())
        .execute(&mut *conn)
        .await?;
        if updated.rows_affected() != 1 {
            return Err(LedgerError::ScopeConflict);
        }
        self.verify(conn, anchor).await?;
        let live: bool = sqlx::query_scalar(
            "SELECT public.vision_lock_execution_fence($1,$2,$3,$4,$5)",
        )
        .bind(c.idempotency_key())
        .bind(lease.dispatch_token())
        .bind(c.publication().tenant_id())
        .bind(c.publication().revision_id())
        .bind(c.attempt())
        .fetch_one(conn)
        .await?;
        live.then_some(()).ok_or(LedgerError::LeaseLost)
    }

    /// Validate the stored receipt against an authenticated journal anchor.
    ///
    /// # Errors
    /// Refuse a missing or mismatched execution, marker or receipt.
    pub async fn verify(
        &self,
        conn: &mut PgConnection,
        anchor: &[u8; 32],
    ) -> Result<(), LedgerError> {
        self.lock(conn, Some(anchor)).await
    }
}
