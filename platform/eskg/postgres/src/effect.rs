//! Co-commit a trusted local effect without surrendering transaction
//! ownership.

use sqlx::PgConnection;

use crate::postgres::Replay;
use crate::{Action, Admitted, Guard, Head, Publication, Refused, State};

/// Trusted SQLx adapter in the journal owner's process. Implementations
/// may lock and update only their own rows. They must never change session
/// settings, transaction boundaries or journal state, call an external
/// service, or dispatch a plugin. This interface is not a sandbox.
pub trait PgEffect {
    /// Acquire a fresh marker under the domain lock, before staging proof.
    fn stage(
        &self,
        connection: &mut PgConnection,
    ) -> impl Future<Output = Result<(), Refused>>;

    /// Bind the execution result to this new activation under the same lock.
    fn seal(
        &self,
        connection: &mut PgConnection,
        head: Head,
    ) -> impl Future<Output = Result<(), Refused>>;

    /// Reconcile both halves without creating a marker or repairing data.
    fn verify(
        &self,
        connection: &mut PgConnection,
        head: Head,
    ) -> impl Future<Output = Result<(), Refused>>;
}

/// Private activation or settled read, with a second local transaction
/// participant. Repeating an activation always fails. Use an independently
/// pinned current read after an uncertain commit.
pub struct PgCoupled<'a, E>(pub &'a mut PgConnection, pub &'a E);

impl<E: PgEffect> Publication for PgCoupled<'_, E> {
    async fn commit(
        &mut self,
        admitted: Admitted<'_, impl Guard>,
    ) -> Result<State, Refused> {
        if !matches!(
            admitted.operation().1,
            Action::Activate(_) | Action::ReadCurrent(_)
        ) {
            return Err(Refused);
        }
        crate::postgres::commit(
            self.0,
            admitted,
            Some(self.1),
            Replay::Current,
        )
        .await
    }
}

/// Type witness for the absence of a local participant in PgJournal.
pub(crate) enum Standalone {}

impl PgEffect for Standalone {
    async fn stage(&self, _: &mut PgConnection) -> Result<(), Refused> {
        match *self {}
    }

    async fn seal(
        &self,
        _: &mut PgConnection,
        _: Head,
    ) -> Result<(), Refused> {
        match *self {}
    }

    async fn verify(
        &self,
        _: &mut PgConnection,
        _: Head,
    ) -> Result<(), Refused> {
        match *self {}
    }
}
