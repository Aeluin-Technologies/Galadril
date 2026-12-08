//! Durable Ray generation claims and exclusive journal ownership contract.

use std::future::Future;
use std::pin::Pin;

use thiserror::Error;

use crate::model::{Affinity, RayActorIdentity, Requirements, WorkerId};

/// A generation that still counts against its original controller and tenant.
#[derive(Clone, Debug)]
pub struct RayClaim {
    /// Generation allocated by Vision.
    pub worker: WorkerId,
    /// Unique creation fence persisted before Ray starts the actor.
    pub nonce: WorkerId,
    /// Original immutable scope for the admission reservation.
    pub affinity: Affinity,
    /// Original resource reservation.
    pub requirements: Requirements,
    /// Positively observed identity, absent before Ray reports readiness.
    pub identity: Option<RayActorIdentity>,
}

/// A failure to read or advance an authoritative generation journal.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum RayJournalError {
    /// Completion of the attempted storage operation is unknown.
    #[error("Ray generation journal is unavailable")]
    Unavailable,
    /// The controller no longer owns the journal's exclusive writer epoch.
    #[error("Ray generation journal owner is fenced")]
    Fenced,
    /// A persisted generation conflicted with its expected identity or state.
    #[error("Ray generation claim is invalid")]
    InvalidClaim,
}

/// The asynchronous result of one journal operation.
pub type RayJournalFuture<'a, T> =
    Pin<Box<dyn Future<Output = Result<T, RayJournalError>> + Send + 'a>>;

/// The durable single-writer authority for one controller's Ray reservations.
///
/// The implementation acquires an exclusive owner epoch before listing
/// claims. Every write and liveness check must fail when that epoch is
/// lost. Confirmations are idempotent and fenced by both generation and
/// creation nonce. Unacknowledged writes have unknown completion.
pub trait RayJournal: Send + 'static {
    /// Lists every generation that still counts toward admission.
    fn outstanding(&mut self) -> RayJournalFuture<'_, Vec<RayClaim>>;

    /// Verifies the controller is still the authoritative journal owner.
    fn ensure_owner(&mut self) -> RayJournalFuture<'_, ()>;

    /// Reserves a fresh generation before any backend start is attempted.
    fn prepare<'a>(
        &'a mut self,
        claim: &'a RayClaim,
    ) -> RayJournalFuture<'a, ()>;

    /// Persists the exact actor that proved the claim's original creation
    /// nonce.
    fn record_identity<'a>(
        &'a mut self,
        worker: WorkerId,
        nonce: WorkerId,
        identity: &'a RayActorIdentity,
    ) -> RayJournalFuture<'a, ()>;

    /// Releases the claim after positive actor exit or a proven local refusal.
    fn confirm_retired(
        &mut self,
        worker: WorkerId,
        nonce: WorkerId,
    ) -> RayJournalFuture<'_, ()>;
}
