//! Offline composition of the Vision ledger and an admitted ESKG estimate.
//!
//! The owner supplies a fresh authorization authority, the exact, already
//! reviewed dossier and the original Vision command. Each operation consumes
//! a dedicated connection, so cancellation never returns an uncertain session
//! to a pool. No promotion, delivery or fallback to the legacy cache.

#![forbid(unsafe_code)]
#![deny(missing_docs)]

use eskg_core::Key;
use eskg_postgres::{
    Action, Authority, Candidate, Command, Commitment, Head, PgCoupled,
    PgEffect, PgJournal, Receipt, Refused, State, transact,
};
use eskg_science::{Dossier, Verified};
use galadril_vision::StudyExecution;
use galadril_vision::ledger::{ExecutionCommand, ExecutionLease};
use sqlx::PgConnection;

mod worker;
pub use worker::{RecoveryAuthority, RecoveryStep, RecoveryWorker};

/// Derive the stable request the owner must authenticate in the complete
/// journal envelope. A digest alone confers no authority.
///
/// # Errors
/// Refuses a missing admission or payload.
pub fn activation_request(
    execution: &ExecutionCommand,
    cache: Commitment,
) -> Result<Key, Refused> {
    let identity =
        StudyExecution::new(execution, cache).map_err(|_| Refused)?;
    Key::new(&identity.request()).map_err(|_| Refused)
}

/// One exact study and sink binding. All material remains private.
pub struct Study<'a, A> {
    host: &'a A,
    owner: Verified<'a, A>,
    command: &'a Command,
    execution: StudyExecution<'a>,
}

impl<'a, A: Authority> Study<'a, A> {
    /// Bind one cache key computed by the owner from the signed inputs.
    /// The owner authenticates the full command, including this request,
    /// the cache computation, GOL roles, epoch, cut and predecessor.
    ///
    /// # Errors
    /// Refuses cross-tenant inputs and request substitution.
    pub fn bind(
        host: &'a A,
        dossier: &'a Dossier,
        command: &'a Command,
        execution: &'a ExecutionCommand,
        cache: Commitment,
    ) -> Result<Self, Refused> {
        if command.scope.tenant.as_str() != execution.publication().tenant_id() ||
            command.request != activation_request(execution, cache)?
        {
            return Err(Refused);
        }
        Ok(Self {
            host,
            owner: Verified::new(host, dossier),
            command,
            execution: StudyExecution::new(execution, cache)
                .map_err(|_| Refused)?,
        })
    }

    /// Retain the immutable obligation after independent proof review.
    ///
    /// # Errors
    /// A previously published study must be reconciled via a current read.
    pub async fn record(
        &self,
        mut conn: PgConnection,
    ) -> Result<i64, Refused> {
        match transact(
            &mut PgJournal(&mut conn),
            &self.owner,
            self.command,
            Action::Record,
        )
        .await?
        {
            State::Recorded(at) => Ok(at),
            State::Active(_) => Err(Refused),
        }
    }

    /// Publish once with the exclusive lease and a complete candidate.
    ///
    /// # Errors
    /// A lost acknowledgement is ambiguous. Reconcile under new authorization.
    pub async fn activate(
        &self,
        mut conn: PgConnection,
        lease: &ExecutionLease,
        candidate: &Candidate,
    ) -> Result<Head, Refused> {
        let marker = Marker {
            execution: &self.execution,
            lease: Some(lease),
        };
        let state = transact(
            &mut PgCoupled(&mut conn, &marker),
            &self.owner,
            self.command,
            Action::Activate(candidate),
        )
        .await?;
        match state {
            State::Active(receipt) => Ok(receipt.head),
            State::Recorded(_) => Err(Refused),
        }
    }

    /// Reconcile both durable halves against an independently pinned frontier.
    ///
    /// # Errors
    /// Refuses pending corrections, stale pins or any partial publication.
    pub async fn current(
        &self,
        mut conn: PgConnection,
        pinned: Head,
    ) -> Result<Receipt, Refused> {
        let marker = Marker {
            execution: &self.execution,
            lease: None,
        };
        let state = transact(
            &mut PgCoupled(&mut conn, &marker),
            &self.owner,
            self.command,
            Action::ReadCurrent(pinned),
        )
        .await?;
        match state {
            State::Active(receipt) => Ok(receipt),
            State::Recorded(_) => Err(Refused),
        }
    }
}

struct Marker<'a> {
    execution: &'a StudyExecution<'a>,
    lease: Option<&'a ExecutionLease>,
}

impl PgEffect for Marker<'_> {
    async fn stage(&self, conn: &mut PgConnection) -> Result<(), Refused> {
        self.execution
            .stage(conn, self.lease.ok_or(Refused)?)
            .await
            .map_err(|_| Refused)
    }

    async fn seal(
        &self,
        conn: &mut PgConnection,
        head: Head,
    ) -> Result<(), Refused> {
        self.execution
            .seal(conn, self.lease.ok_or(Refused)?, &head.digest)
            .await
            .map_err(|_| Refused)
    }

    async fn verify(
        &self,
        conn: &mut PgConnection,
        head: Head,
    ) -> Result<(), Refused> {
        self.execution
            .verify(conn, &head.digest)
            .await
            .map_err(|_| Refused)
    }
}
