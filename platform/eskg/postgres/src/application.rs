//! Trusted host and persistence boundaries. No storage dependency.

use crate::{Candidate, Command, Head, State};

/// Opaque refusal. Reconcile under fresh admission after any failed attempt.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Refused;

impl std::fmt::Display for Refused {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("publication unavailable")
    }
}

impl std::error::Error for Refused {}

/// Internal operation. None of these actions releases information externally.
#[derive(Clone, Copy)]
pub enum Action<'a> {
    /// Record immutable input and its single work obligation.
    Record,
    /// Publish this independently verified completion.
    Activate(&'a Candidate),
    /// Look up the exact activated operation, including historical versions.
    Read,
    /// Recover only the independently pinned activation at a settled frontier.
    /// The caller must authenticate this head in addition to the predecessor.
    ReadCurrent(Head),
}

/// Fenced checkpoints for cancellation and revalidation.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Stage {
    /// Locked the visibility domain, before inspecting any retry.
    Locked,
    /// Inserted an unpublished input.
    Input,
    /// Work and journal staged together.
    Scheduled,
    /// Stored output and proof.
    Proof,
    /// Stored the complete reverse index.
    Postings,
    /// Stored delivery intent.
    Intent,
    /// Bound a receipt to the predecessor and publication frontier.
    Published,
    /// Immediate pre-commit decision, including for exact retries and reads.
    Commit,
}

/// Independent decisions required together.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Rights {
    /// Custody of the exact prior state, historical policy and dependencies.
    Historical,
    /// Present rights, live authorization epoch and intended new state.
    Current,
}

/// Trusted serialization through a private commit. Dropping this guard
/// must never authorize external delivery. Distributed revocation must also
/// serialize on the same durable domain fence for ambiguous commits.
pub trait Guard {
    /// Revalidate the exact verified principal and scope, committed prefix,
    /// bindings, solver output, evidence, postings and intent whenever
    /// present. Include excluded members and cancellation. Return false on
    /// uncertainty.
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool;
}

/// Host-supplied policy, custody and canonicalization boundary.
pub trait Authority {
    /// Live permit retained until the storage future completes.
    type Permit<'a>: Guard
    where
        Self: 'a;
    /// Independently authorize this input, its predecessor, business key,
    /// grant, payload, output if supplied and integrity pins before lookup.
    /// Verify canonical bytes with the owning system, including on retry.
    ///
    /// # Errors
    /// Refuse stale, unauthorized, malformed or incomplete requests.
    fn admit<'a>(
        &'a self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<Self::Permit<'a>, Refused>;
}

/// Unforgeable within the storage interface. Only the admission operation
/// can pair these exact request references with a live permit.
pub struct Admitted<'a, G> {
    pub(crate) command: &'a Command,
    pub(crate) action: Action<'a>,
    pub(crate) guard: &'a G,
}

impl<G: Guard> Admitted<'_, G> {
    /// Exact pre-admitted command and operation.
    pub fn operation(&self) -> (&Command, Action<'_>) {
        (self.command, self.action)
    }

    /// Revalidate the exact historical and current obligations together.
    ///
    /// # Errors
    /// Any missing authorization or cancellation refuses the transaction.
    pub fn check(
        &self,
        stage: Stage,
        state: Option<&State>,
    ) -> Result<(), Refused> {
        for rights in [Rights::Historical, Rights::Current] {
            if !self.guard.check(
                rights,
                stage,
                self.command,
                self.action,
                state,
            ) {
                return Err(Refused);
            }
        }
        Ok(())
    }
}

/// Application-owned private storage port.
pub trait Publication {
    /// Compare the expected predecessor and fence under lock. Reauthorize
    /// prior to lookup and immediately before commit. No unguarded handoff.
    fn commit(
        &mut self,
        admitted: Admitted<'_, impl Guard>,
    ) -> impl Future<Output = Result<State, Refused>>;
}

/// Verify local bounds and obtain an independent live permit before storage.
///
/// # Errors
/// A refusal after a lost connection can include a committed operation.
/// Retry the identical command with fresh authorization to reconcile.
pub async fn transact(
    store: &mut impl Publication,
    authority: &impl Authority,
    command: &Command,
    action: Action<'_>,
) -> Result<State, Refused> {
    command.validate()?;
    if let Action::Activate(result) = action {
        result.validate()?;
    }
    let guard = authority.admit(command, action)?;
    store
        .commit(Admitted {
            command,
            action,
            guard: &guard,
        })
        .await
}
