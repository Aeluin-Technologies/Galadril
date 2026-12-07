//! Host-owned port for admission, effect permits and signed execution
//! evidence.

use std::future::Future;

use serde::Serialize;
use serde::de::DeserializeOwned;

use crate::gol::GolError;

/// Private authorization operations the authority must support.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AuthorizationOperation {
    /// Opens a scoped execution admission.
    Open,
    /// Resumes command-derived, signed lineage.
    Resume,
    /// Authorizes release while the effect remains in flight.
    Begin,
    /// Authorizes release and binds exact statement evidence.
    BeginAttested,
    /// Completes a held authorization with its observed disposition.
    Finish,
    /// Verifies the scope permitted to read execution state.
    CheckpointLookup,
    /// Seals a completed result for replay.
    CheckpointIssue,
    /// Recovers authorization from a sealed, exact result.
    CheckpointRestore,
    /// Seals a confirmed effect-free native computation.
    CheckpointSealNative,
}

/// Exchanges a versioned operation with the trusted authorization authority.
/// Implementations must preserve scope and bind each response to its request.
pub trait AuthorizationPort: Send + Sync {
    /// Indicates whether the configured workload can request handoff issuance.
    fn has_handoff_issuer(&self) -> bool {
        false
    }

    /// Executes one explicit authorization operation.
    /// # Errors
    /// Reports invalid requests, refusal or unavailable authority without
    /// exposing credentials.
    fn request<P: Serialize + Sync, R: DeserializeOwned>(
        &self,
        operation: AuthorizationOperation,
        payload: &P,
    ) -> impl Future<Output = Result<R, GolError>> + Send;
}
