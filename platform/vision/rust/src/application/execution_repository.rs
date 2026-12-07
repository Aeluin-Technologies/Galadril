//! Atomic execution ownership, completion and replay port.

use std::future::Future;

use serde_json::{Map, Value};

use crate::ledger::{
    Claim, CompletedResult, ExecutionCommand, ExecutionDiagnostic,
    ExecutionLease, FailureDisposition, LedgerError, NativeRecoveryCandidate,
    PreparedNativeRecovery, PreparedNativeResult, ResultWire,
    VerifiedNativeInput, VerifiedNativeRecovery,
};
use crate::{ResultCheckpoint, StagingAdmission};

/// Reads identity outcomes independently of the scientific runtime.
/// The result comes from the same tenant-fenced transaction as the update.
pub trait IdentityResolution: Send + Sync {
    /// Reads the exact identity result committed with its tenant catalogue.
    ///
    /// # Errors
    ///
    /// Fails for a missing active fence, a scope conflict, or a marker without
    /// its journaled result.
    fn identity_output(
        &self,
        _lease: &ExecutionLease,
    ) -> impl Future<Output = Result<Option<Map<String, Value>>, LedgerError>> + Send
    {
        async { Err(LedgerError::InvalidState) }
    }
}

/// Durable ownership port for an at-least-once command transport.
pub trait ExecutionRepository: IdentityResolution {
    /// Reads a completed result after Gateway authorizes its signed lineage.
    ///
    /// A lookup does not claim work or create write authority.
    ///
    /// # Errors
    ///
    /// Fails for invalid scope, corrupt replay data, or unavailable storage.
    fn lookup_completed(
        &self,
        command: &ExecutionCommand,
    ) -> impl Future<Output = Result<Option<CompletedResult>, LedgerError>> + Send;

    /// Acquires eligible work or recovers its durable publication outcome.
    ///
    /// # Errors
    ///
    /// Fails if the command scope conflicts, the attempt is invalid, or the
    /// storage transaction cannot finish.
    fn claim_execution(
        &self,
        command: &ExecutionCommand,
    ) -> impl Future<Output = Result<Claim, LedgerError>> + Send;

    /// Renews an active lease under the store's authoritative clock.
    ///
    /// # Errors
    ///
    /// Fails if the lease has lost write authority or storage is unavailable.
    fn renew(
        &self,
        lease: &ExecutionLease,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;

    /// Checks the durable sink marker under this lease's current write fence.
    ///
    /// # Errors
    ///
    /// Fails if the lease has lost write authority or storage is unavailable.
    fn sink_effect_committed(
        &self,
        lease: &ExecutionLease,
    ) -> impl Future<Output = Result<bool, LedgerError>> + Send;

    /// Reads the result journaled in the worker's fenced effect transaction.
    ///
    /// # Errors
    ///
    /// Fails for missing write authority, corrupt state, or unavailable
    /// storage.
    fn effect_result(
        &self,
        lease: &ExecutionLease,
    ) -> impl Future<Output = Result<Option<Map<String, Value>>, LedgerError>> + Send;

    /// Persists an exact result before invoking Gateway's checkpoint issuer.
    ///
    /// # Errors
    ///
    /// Fails for conflicting staged bytes or admission, an invalid result, or
    /// loss of the active write fence.
    fn stage_completion(
        &self,
        lease: &ExecutionLease,
        result: &ResultWire,
        admission: &StagingAdmission<'_>,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;

    /// Recovers staged bytes only under the original admission and active
    /// lease.
    ///
    /// # Errors
    ///
    /// Fails on a rotated admission, corrupt state, or an inactive lease.
    fn prepared_completion(
        &self,
        lease: &ExecutionLease,
        admission: &StagingAdmission<'_>,
    ) -> impl Future<Output = Result<Option<ResultWire>, LedgerError>> + Send;

    /// Stages a candidate under verified input for effect-free native work.
    ///
    /// # Errors
    ///
    /// Fails for a stale lease, effect-bearing work, or an incompatible stage.
    fn stage_native_completion(
        &self,
        _lease: &ExecutionLease,
        _result: &ResultWire,
        _evidence: &VerifiedNativeInput,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send {
        async { Err(LedgerError::InvalidState) }
    }

    /// Reads an exact staged candidate under the original admission.
    ///
    /// An input digest does not replace the calculation's accumulated GOL
    /// disclosure state.
    ///
    /// # Errors
    ///
    /// Fails for mismatched evidence, an unbound candidate, or an inactive
    /// lease.
    fn prepared_native_completion(
        &self,
        _lease: &ExecutionLease,
        _evidence: &VerifiedNativeInput,
    ) -> impl Future<Output = Result<Option<PreparedNativeResult>, LedgerError>>
    + Send {
        async { Err(LedgerError::InvalidState) }
    }

    /// Commits exact staged bytes under the original admission.
    ///
    /// # Errors
    ///
    /// Fails for invalid scope, changed bytes, committed effects, or invalid
    /// checkpoint.
    fn complete_native(
        &self,
        _lease: ExecutionLease,
        _result: &ResultWire,
        _checkpoint: &ResultCheckpoint,
        _evidence: &VerifiedNativeInput,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send {
        async { Err(LedgerError::InvalidState) }
    }

    /// Reads a proof-backed candidate under exact verified input and a live
    /// fence.
    ///
    /// # Errors
    ///
    /// Fails for a stale lease, different scope, or unavailable storage.
    fn prepared_native_recovery(
        &self,
        _lease: &ExecutionLease,
        _scope: &VerifiedNativeRecovery,
    ) -> impl Future<Output = Result<NativeRecoveryCandidate, LedgerError>> + Send
    {
        async { Err(LedgerError::InvalidState) }
    }

    /// Stages exact native result bytes and a confirmed Gateway baseline
    /// atomically.
    ///
    /// # Errors
    ///
    /// Fails on a stale lease, incompatible existing stage or invalid result.
    fn stage_native_recovery(
        &self,
        _lease: &ExecutionLease,
        _candidate: &PreparedNativeRecovery,
        _evidence: &VerifiedNativeInput,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send {
        async { Err(LedgerError::InvalidState) }
    }

    /// Completes an exact native candidate after Gateway seals its result
    /// hash.
    ///
    /// # Errors
    ///
    /// Fails for stale ownership, different staged bytes or proof, or invalid
    /// checkpoint.
    fn complete_native_recovery(
        &self,
        _lease: ExecutionLease,
        _candidate: &PreparedNativeRecovery,
        _checkpoint: &ResultCheckpoint,
        _scope: &VerifiedNativeRecovery,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send {
        async { Err(LedgerError::InvalidState) }
    }

    /// Commits the exact result and signed checkpoint before publication.
    ///
    /// # Errors
    ///
    /// Fails if the result conflicts with the execution scope, the lease has
    /// lost write authority, or storage is unavailable.
    fn complete(
        &self,
        lease: ExecutionLease,
        result: &ResultWire,
        checkpoint: &ResultCheckpoint,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;

    /// Publishes a durable retry or terminal decision for later broker
    /// delivery.
    ///
    /// # Errors
    ///
    /// Fails if the requested retry would overflow the attempt counter, the
    /// lease has lost write authority, sink effects already committed, or
    /// storage is unavailable.
    fn fail(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
        disposition: FailureDisposition,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;

    /// Commits terminal failure for an exact, durably journaled causal
    /// failure.
    ///
    /// Retains the worker journal and prevents execution retries.
    ///
    /// # Errors
    ///
    /// Fails for a missing or invalid journal, an inactive lease, or
    /// unavailable storage.
    fn fail_committed_causal(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;

    /// Releases the lease before dispatch or after confirmed external drain.
    ///
    /// # Errors
    ///
    /// Fails if the lease has lost write authority, sink effects already
    /// committed, or storage is unavailable.
    fn defer(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
    ) -> impl Future<Output = Result<(), LedgerError>> + Send;
}
