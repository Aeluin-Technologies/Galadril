//! A deliberately narrow repository for the already committed causal effect.
//! Even completed lookups must pass today's policy and the pending-cut check.

use galadril_vision::execution_repository::IdentityResolution;
use galadril_vision::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionDiagnostic,
    ExecutionLease, ExecutionLedger, FailureDisposition, LedgerError,
    ResultWire,
};
use galadril_vision::{ResultCheckpoint, StagingAdmission};
use serde_json::{Map, Value};

use super::{RecoveryAuthority, RecoveryStep, Session};

impl<A: RecoveryAuthority> IdentityResolution for &Session<'_, A> {}

impl<A: RecoveryAuthority> ExecutionLedger for &Session<'_, A>
where
    for<'p> A::Permit<'p>: Send + Sync,
{
    async fn lookup_completed(
        &self,
        c: &ExecutionCommand,
    ) -> Result<Option<CompletedResult>, LedgerError> {
        self.run(RecoveryStep::Lookup, async move |mut tx| {
            tx.completed(c).await
        })
        .await
    }

    async fn claim_execution(
        &self,
        c: &ExecutionCommand,
    ) -> Result<Claim, LedgerError> {
        let duration = self.worker.duration;
        self.run(RecoveryStep::Reclaim, async move |mut tx| {
            tx.reclaim(c, duration).await
        })
        .await
    }

    async fn renew(&self, lease: &ExecutionLease) -> Result<(), LedgerError> {
        let duration = self.worker.duration;
        self.run(RecoveryStep::Renew, async move |mut tx| {
            tx.renew(lease, duration).await
        })
        .await
    }

    async fn sink_effect_committed(
        &self,
        lease: &ExecutionLease,
    ) -> Result<bool, LedgerError> {
        Ok(self.effect_result(lease).await?.is_some())
    }

    async fn effect_result(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Option<Map<String, Value>>, LedgerError> {
        self.run(RecoveryStep::Effect, async move |tx| {
            tx.receipt(lease).await.map(Some)
        })
        .await
    }

    async fn stage_completion(
        &self,
        lease: &ExecutionLease,
        wire: &ResultWire,
        admission: &StagingAdmission<'_>,
    ) -> Result<(), LedgerError> {
        self.run(RecoveryStep::Prepare, async move |mut tx| {
            tx.stage(lease, wire, admission).await
        })
        .await
    }

    async fn prepared_completion(
        &self,
        lease: &ExecutionLease,
        admission: &StagingAdmission<'_>,
    ) -> Result<Option<ResultWire>, LedgerError> {
        self.run(RecoveryStep::Prepared, async move |mut tx| {
            tx.prepared(lease, admission).await
        })
        .await
    }

    async fn complete(
        &self,
        lease: ExecutionLease,
        wire: &ResultWire,
        checkpoint: &ResultCheckpoint,
    ) -> Result<(), LedgerError> {
        self.run(RecoveryStep::Complete, async move |mut tx| {
            tx.complete(&lease, wire, checkpoint).await
        })
        .await
    }

    async fn fail(
        &self,
        _: ExecutionLease,
        _: ExecutionDiagnostic,
        _: FailureDisposition,
    ) -> Result<(), LedgerError> {
        Err(LedgerError::SinkEffectCommitted)
    }

    async fn defer(
        &self,
        _: ExecutionLease,
        _: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        Err(LedgerError::SinkEffectCommitted)
    }

    async fn fail_committed_causal(
        &self,
        _: ExecutionLease,
        _: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        Err(LedgerError::SinkEffectCommitted)
    }
}
