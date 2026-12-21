//! Registry owns immutable tenant source state and serializes lifecycle edits.

use anyhow::Result;
use galadril_registry::domain::acquisition::{SourceChange, Sources};

/// Bounded, actionable Registry rejections safe for an admitted operator.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Rejection {
    Conflict,
    Quota,
    Transition,
}

impl std::fmt::Display for Rejection {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Conflict => "Source revision changed",
            Self::Quota => "Source quota exhausted",
            Self::Transition => "Source transition unavailable",
        })
    }
}

impl std::error::Error for Rejection {}

/// Read and compare-and-swap a tenant's source head.
#[async_trait::async_trait]
pub(crate) trait SourceRegistry: Send + Sync {
    /// Returns tombstones as well as current configurations.
    ///
    /// # Errors
    /// Fails if the tenant head is unavailable or malformed.
    async fn get(&self, tenant: &str) -> Result<Sources>;

    /// Returns the new snapshot after a durable tenant commit.
    ///
    /// # Errors
    /// Rejects stale revisions, illegal transitions and storage failures.
    async fn change(
        &self,
        tenant: &str,
        author: &str,
        expected: &str,
        change: SourceChange,
    ) -> Result<Sources>;
}
