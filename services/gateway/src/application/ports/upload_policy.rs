//! Live authorization of ingestion contracts and their immutable revisions.

use anyhow::Result;
use sha2::{Digest, Sha256};

use crate::application::usecases::authorization::QueryContext;
use crate::domain::upload::{Declaration, Route};

/// Bind reservations to stable authorization facts on both upload paths.
/// Current time and interactive credentials require a fresh decision.
///
/// # Errors
/// Returns an error if the request context cannot be serialized.
pub(crate) fn context_hash(context: &QueryContext) -> Result<Vec<u8>> {
    // Request IDs, MFA and time are re-evaluated, never reused as credentials.
    Ok(Sha256::digest(serde_json::to_vec(&(
        &context.role,
        &context.region,
        context.internal_device,
        &context.entity_id,
        &context.modality,
        &context.state_type,
        &context.gis_zone,
    ))?)
    .to_vec())
}

/// Facts about one scoped document prior to reservation or promotion.
pub struct DocumentClaim<'a> {
    pub scope: &'a str,
    pub name: &'a str,
    pub mime: &'a str,
    pub size: i64,
}

/// Re-resolve the exact destination on every admission and deferred effect.
#[async_trait::async_trait]
pub trait UploadPolicy: Send + Sync {
    /// Resolve a single published route under the caller's current authority.
    async fn resolve(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        group: &str,
        declaration: &Declaration,
        raw_key: &str,
    ) -> Result<Route>;

    /// Restrict queries to a currently readable contract generation.
    async fn read_pin(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _scope: &str,
    ) -> Result<String> {
        anyhow::bail!("Document access unavailable")
    }

    /// Reauthorize the published document contract for a reader.
    async fn read(
        &self,
        _tenant: &str,
        _user: &str,
        _context: &QueryContext,
        _claim: DocumentClaim<'_>,
    ) -> Result<String> {
        anyhow::bail!("Document access unavailable")
    }

    /// Bind an authorized library scope to the current approved GOL
    /// generation.
    async fn document(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        claim: DocumentClaim<'_>,
    ) -> Result<String>;
}

/// Terminal absence or ambiguity after a complete, authorized resolution.
#[derive(Debug)]
pub struct DestinationUnavailable;

impl std::fmt::Display for DestinationUnavailable {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Upload destination unavailable")
    }
}

impl std::error::Error for DestinationUnavailable {}
