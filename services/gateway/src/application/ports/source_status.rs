//! Durable scheduling and fencing for approved Registry generations.

use anyhow::Result;
use galadril_registry::domain::acquisition::Source;

/// Single-use worker capability. Never expose the token in diagnostics.
pub(crate) struct Lease {
    pub token: String,
    /// Probe results cannot carry an observation or authorize ingestion.
    pub probe: bool,
}

/// The caller must supply a freshly authorized Registry snapshot. A lease
/// fences duplicate completions, but cannot confer downstream authority.
#[async_trait::async_trait]
pub(crate) trait SourceStatusStore: Send + Sync {
    /// Consume a signed request nonce across all replicas of one worker.
    /// Authenticate and verify the 30-second clock window before reserving.
    /// Reject replay and capacity exhaustion without evicting live entries.
    async fn reserve_nonce(
        &self,
        tenant: &str,
        worker: &str,
        nonce: &str,
    ) -> Result<()>;

    /// Observe the latest generation, invalidating all older leases. Returns
    /// only idle, testing, ready, running, error or unavailable.
    async fn status(&self, tenant: &str, source: &Source) -> Result<String>;

    /// Queue a single test for a validated or suspended source.
    async fn probe(
        &self,
        tenant: &str,
        source: &Source,
        min_interval_seconds: u32,
    ) -> Result<()>;

    /// Serialize due active work or an explicitly queued test. A lost
    /// replica may be replaced after 60 seconds on the database clock.
    async fn claim(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        min_interval_seconds: u32,
    ) -> Result<Option<Lease>>;

    /// Reserve completion once, before any effect. Stale, expired, foreign
    /// and replayed capabilities fail closed, including concurrent replays.
    async fn check(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
    ) -> Result<Lease>;

    /// Settle the checked capability once with a closed outcome. Losing the
    /// lease never changes the status of a replacement worker.
    async fn finish(
        &self,
        tenant: &str,
        source: &Source,
        worker: &str,
        replica: &str,
        token: &str,
        result: &str,
    ) -> Result<()>;
}
