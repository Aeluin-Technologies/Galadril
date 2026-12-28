//! Composition with the independent publication authority.

use eskg_postgres::{
    Action, Authority, Canonical, Command, Guard, Refused, Rights, Stage,
    State,
};

use crate::Dossier;

/// Require the exact reviewed study in addition to fresh host admission.
/// The host authenticates the whole scope, issuer, definition, prior head,
/// clock and all historical and current obligations, including omitted rows.
/// One stable domain per issuer and study is required in this profile.
pub struct Verified<'a, A> {
    owner: &'a A,
    study: &'a Dossier,
}

impl<'a, A: Authority> Verified<'a, A> {
    /// Retain the host's live policy boundary and a privately held dossier.
    pub const fn new(owner: &'a A, study: &'a Dossier) -> Self {
        Self { owner, study }
    }
}

/// Held across the storage transaction, including recovery and commit.
pub struct Permit<'a, G> {
    guard: G,
    study: &'a Dossier,
}

impl<A: Authority> Authority for Verified<'_, A> {
    type Permit<'a>
        = Permit<'a, A::Permit<'a>>
    where
        Self: 'a;

    fn admit<'a>(
        &'a self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<Self::Permit<'a>, Refused> {
        let guard = self.owner.admit(command, action)?;
        let scope = &command.scope;
        let study = self.study;
        if Canonical::digest(scope.tenant.as_str().as_bytes()) != study.tenant ||
            scope.destination.as_str() != study.destination.as_str() ||
            scope.purpose.as_str() != study.purpose.as_str() ||
            scope.operation.as_str() != "study.estimate.v1" ||
            command.business.as_str() != study.run() ||
            command.cut != study.cut() ||
            &command.payload != study.manifest() ||
            matches!(action, Action::Activate(result) if !study.matches(result))
        {
            return Err(Refused);
        }
        Ok(Permit { guard, study })
    }
}

impl<G: Guard> Guard for Permit<'_, G> {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool {
        if let Some(State::Active(receipt)) = observed &&
            !self.study.matches(&receipt.result)
        {
            return false;
        }
        self.guard.check(rights, stage, command, action, observed)
    }
}
