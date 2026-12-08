//! Access to trusted, immutable runtime publications.

use std::future::Future;

use thiserror::Error;

use crate::publication::{
    Publication, PublicationCatalog, PublicationError, PublicationId, TenantId,
};

/// Registry failures grouped by whether a publication poll can retry them.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum PublicationReadError {
    /// The tenant or publication does not exist yet, or Registry is
    /// unavailable.
    #[error("runtime publication is unavailable")]
    Pending,
    /// Registry rejected the service request.
    #[error("registry rejected runtime publication request")]
    Rejected,
    /// Registry returned inconsistent response coordinates or a malformed
    /// page.
    #[error("invalid registry publication response")]
    InvalidResponse,
    /// The requested or returned publication violates a Vision invariant.
    #[error(transparent)]
    Publication(#[from] PublicationError),
}

/// Loads only revisions compiled and admitted by the publication authority.
pub trait PublicationRepository: Sync {
    /// Loads the exact immutable revision selected by a worker.
    /// # Errors
    /// Rejects inconsistent coordinates, refused reads or unavailable
    /// revisions.
    fn pinned(
        &self,
        identity: &PublicationId,
    ) -> impl Future<Output = Result<Publication, PublicationReadError>> + Send;

    /// Loads the current trusted catalogue, optionally scoped to known
    /// tenants.
    /// # Errors
    /// Rejects ambiguous publications, denied tenant scope or unavailable
    /// data.
    fn snapshot(
        &self,
        tenants: Option<&[TenantId]>,
    ) -> impl Future<Output = Result<PublicationCatalog, PublicationReadError>> + Send;
}
