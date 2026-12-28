use crate::{
    Cancellation, Error, Journal, Key, Provenance, Record, Ref, RevisionHead,
    Stable, TimeFilter,
};

/// Private request supplied by a trusted adapter. Knowledge of these values
/// conveys no authority. The host checks them against an independent binding.
pub struct HistoryRead {
    /// Verified principal, workload, purpose, destination and operation.
    pub scope: Key,
    /// Complete visibility-compatible publication domain.
    pub domain: Key,
    /// Exact authenticated journal and proof-generation manifest.
    pub manifest: Ref,
    /// Exact closed membership declaration, including absent lines.
    pub selector: Ref,
    /// Requested historical line. Its tenant also scopes the request.
    pub line: Stable,
    /// Phenomenon constraint on the published head.
    pub filter: TimeFilter,
    /// Pinned published position in this domain.
    pub cut: u64,
    /// Host-approved private work limit for traversal and authorization.
    pub budget: usize,
}

/// The authority authenticates these exact objects together, including the
/// complete journal prefix, selection, proof occurrences and control inputs.
#[derive(Clone, Copy)]
pub struct HistoryContext<'a> {
    /// Complete trusted request.
    pub request: &'a HistoryRead,
    /// Private immutable history.
    pub journal: &'a Journal,
    /// Complete frozen explanations and historical lineage for this read.
    pub provenance: &'a Provenance,
}

/// Independently required policy decisions for historical release.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RightsAt {
    /// Historical domain policy, obligations and original line transitions.
    Historical,
    /// Present rights including revocation and release to the destination.
    Current,
}

/// Private influences. A witness is never pruned based on an access denial.
#[derive(Clone, Copy)]
pub enum HistoryObligation<'a> {
    /// Exact selection semantics including an empty domain result.
    Selection {
        /// Whole head before filtering, including any tombstone.
        head: Option<&'a RevisionHead>,
        /// Whether its live extent matches the query.
        matched: bool,
    },
    /// One immutable pin including controls, alternatives and leaf manifests.
    Pin(&'a Ref),
    /// Terminal pin outside the proof-output index. Require exact custody,
    /// predecessor closure, provenance, authority, and availability no later
    /// than the consumer. This applies also to journal-owned terminal objects.
    External {
        /// Immutable activity, evidence, definition, source or other control.
        pin: &'a Ref,
        /// Original consuming revision and its private recording position.
        consumer: &'a RevisionHead,
    },
    /// Authenticated authority, proof and label of an exact change, including
    /// any retirement, replacement, split, merge or gap.
    Transition(&'a RevisionHead),
}

/// Host-owned authentication, authorization and delivery boundary.
pub trait HistoryAuthority {
    /// Exclusive delivery guard retaining the validated generation.
    type Fence<'a>: HistoryFence
    where
        Self: 'a;

    /// Authenticate the entire context before opening private state. Require a
    /// complete authorized domain and verify the external journal and proof
    /// anchors. Validate old and current scope, selector, budget and audience.
    ///
    /// # Errors
    /// Reject forged, incomplete, stale or unavailable bindings.
    fn admit(&self, context: HistoryContext<'_>) -> Result<(), Error>;

    /// Re-admit this same context under serialization with revocation, policy
    /// and publication changes. Hold protection through the actual handoff.
    ///
    /// # Errors
    /// Refuse if serialization, freshness or renewed admission fails.
    fn fence<'a>(
        &'a self,
        context: HistoryContext<'a>,
    ) -> Result<Self::Fence<'a>, Error>;
}

/// Sole ordinary read projection. The protected recipient gets the admitted
/// record or absence. History metadata requires a separate audit operation.
pub struct HistoryOutput<'a> {
    pub(super) record: Option<Record>,
    pub(super) cancel: &'a dyn Cancellation,
}

impl HistoryOutput<'_> {
    /// Check cancellation at the protected handoff.
    ///
    /// # Errors
    /// Refuse a withdrawn request.
    pub fn record(&self) -> Result<Option<&Record>, Error> {
        if self.cancel.cancelled() {
            return Err(Error::Denied);
        }
        Ok(self.record.as_ref())
    }
}

/// A trusted host guard. Dropping it aborts delivery. Implementations must
/// not expose checks, private diagnostics or intermediate results.
pub trait HistoryFence {
    /// Authorize an exact influence, including full leaf custody, external
    /// lineage, selector completeness, historic rights and mandatory IFC.
    /// For transitions verify the complete change evidence even for deletions.
    ///
    /// # Errors
    /// Refuse incomplete, unauthorized, revoked or ambiguous evidence.
    fn check(
        &self,
        at: RightsAt,
        obligation: HistoryObligation<'_>,
    ) -> Result<(), Error>;

    /// Consume the guard at the authorized destination. Revalidate live
    /// authority and cancellation atomically with the protected handoff.
    /// Neither a queued callback nor a detached response is a handoff.
    ///
    /// # Errors
    /// Abort without disclosure if the fence is lost or delivery is unsafe.
    fn emit(self, output: HistoryOutput<'_>) -> Result<(), Error>;
}
