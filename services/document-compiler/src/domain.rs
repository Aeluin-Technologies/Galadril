//! Queue state contains identifiers and delegation metadata, never document
//! bytes.

const COMPILATION_LEASE_MILLIS: i64 = 90_000;

/// Returns the Unix millisecond deadline for a full compilation lease.
///
/// A claim whose deadline falls outside the persisted timestamp range is
/// rejected even if a shorter lease would fit.
pub(super) fn claim_lease_deadline(claimed_at_ms: i64) -> Option<i64> {
    claimed_at_ms.checked_add(COMPILATION_LEASE_MILLIS)
}

/// Identifiers and deferred authority for a newly admitted compilation.
pub struct NewJob {
    pub id: String,
    pub tenant: String,
    pub actor: String,
    pub generation: String,
    pub fingerprint: String,
    pub capability: String,
    pub template_id: String,
    pub template_version: String,
}

/// Snapshot of the job and lease state persisted by the queue.
#[derive(Clone)]
pub struct Job {
    pub id: String,
    pub tenant: String,
    pub actor: String,
    pub generation: String,
    pub fingerprint: String,
    pub capability: String,
    pub template_id: String,
    pub template_version: String,
    pub status: String,
    pub failure: String,
    pub lease: String,
    /// Absolute Unix millisecond deadline recorded when the lease was issued.
    pub lease_until: i64,
    pub attempts: i32,
    pub created_at: i64,
}
