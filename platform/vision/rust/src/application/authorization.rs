//! Business operations required from the GOL authority.

use std::future::Future;

use crate::gol::GolError;
pub use crate::gol::checkpoint::{
    IssueBody, IssueResponse, LookupBody, LookupResponse, NativeSealBody,
    RestoreBody,
};
pub use crate::gol::{
    Begin, Completed, Finish, Lease, OpenBody, PermitResponse, ResumeBody,
    ResumedAdmission,
};

/// Authorizes admissions, effect transfers and replay evidence.
pub trait AuthorizationPort: Send + Sync {
    /// Whether this workload may issue input attestations.
    fn has_handoff_issuer(&self) -> bool {
        false
    }

    /// Performs open admission for an exact scope.
    fn open_admission(
        &self,
        evidence: &OpenBody<'_>,
    ) -> impl Future<Output = Result<Lease, GolError>> + Send;

    /// Performs resume lineage for an exact scope.
    fn resume_lineage(
        &self,
        evidence: &ResumeBody<'_>,
    ) -> impl Future<Output = Result<ResumedAdmission, GolError>> + Send;

    /// Performs begin transfer for an exact scope.
    fn begin_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> impl Future<Output = Result<PermitResponse, GolError>> + Send;

    /// Performs begin attested transfer for an exact scope.
    fn begin_attested_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> impl Future<Output = Result<PermitResponse, GolError>> + Send;

    /// Performs finish transfer for an exact scope.
    fn finish_transfer(
        &self,
        evidence: &Finish<'_>,
    ) -> impl Future<Output = Result<Completed, GolError>> + Send;

    /// Performs authorize lookup for an exact scope.
    fn authorize_lookup(
        &self,
        evidence: &LookupBody<'_>,
    ) -> impl Future<Output = Result<LookupResponse, GolError>> + Send;

    /// Performs issue checkpoint for an exact scope.
    fn issue_checkpoint(
        &self,
        evidence: &IssueBody<'_>,
    ) -> impl Future<Output = Result<IssueResponse, GolError>> + Send;

    /// Performs restore checkpoint for an exact scope.
    fn restore_checkpoint(
        &self,
        evidence: &RestoreBody<'_>,
    ) -> impl Future<Output = Result<ResumedAdmission, GolError>> + Send;

    /// Performs seal native recovery for an exact scope.
    fn seal_native_recovery(
        &self,
        evidence: &NativeSealBody<'_>,
    ) -> impl Future<Output = Result<IssueResponse, GolError>> + Send;
}
