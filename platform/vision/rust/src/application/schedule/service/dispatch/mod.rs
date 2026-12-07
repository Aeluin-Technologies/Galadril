//! Ports and outcomes for causal schedule dispatch.

use std::future::Future;

use super::{ScheduleError, ScheduledAuthorization, ScheduledOccurrence};

/// Acquires an existing Gateway-signed, source-bound occurrence authorization.
pub trait ScheduledAdmissionProvider: Sync {
    /// Returns the proof for this exact command ID or a deliberate denial.
    ///
    /// The provider must present fresh authority for this publication, target,
    /// instant, and source. Publication discovery and GOL authorization are
    /// separate. An unavailable authorization service should return an
    /// error to retain the occurrence for bounded replay.
    ///
    /// # Errors
    ///
    /// Reports an unavailable authorization service or invalid response.
    fn admission(
        &self,
        occurrence: &ScheduledOccurrence<'_>,
    ) -> impl Future<
        Output = Result<Option<ScheduledAuthorization>, ScheduleError>,
    > + Send;
}

/// Outcome after polling a causal schedule once.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ScheduledDispatch {
    /// No occurrence is due at the supplied time.
    Idle,
    /// The authority returned a deliberate denial without publishing.
    Denied,
    /// Both the addressed command and its accepted lineage reached Kafka.
    Published,
}
