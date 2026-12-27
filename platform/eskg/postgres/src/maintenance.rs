//! Exact bridge from the independently checked GOL maintenance generation.

use eskg_gol::maintenance::State as Verified;

use crate::{
    Action, Authority, Candidate, Canonical, Command, Guard, Posting, Refused,
    Rights, Stage, State,
};

impl Command {
    /// Require the host-admitted occurrence manifest and the exact next
    /// GOL generation. The host separately authenticates the previous anchor.
    ///
    /// # Errors
    /// Rejects inconsistent routing, revision, archive, cut or manifest.
    pub fn check_maintenance(&self, state: &Verified) -> Result<(), Refused> {
        self.validate()?;
        let successor =
            self.expected.position.checked_add(1).ok_or(Refused)?;
        if state.tenant() != self.scope.tenant.as_str() ||
            state.domain() != self.scope.domain.as_str() ||
            state.revision() !=
                u64::try_from(successor).map_err(|_| Refused)? ||
            state.definition() != self.definition ||
            state.commitment() != self.cut ||
            state.manifest() != self.payload.bytes() ||
            state.postings().len() > crate::binding::MAX_POSTINGS ||
            !(1..=crate::binding::MAX_BYTES).contains(&state.output().len()) ||
            !(1..=crate::binding::MAX_BYTES)
                .contains(&state.certificate().len())
        {
            return Err(Refused);
        }
        Ok(())
    }
}

impl Candidate {
    /// Bind the exact output, certificate and ordered rule and occurrence
    /// dependencies. Never reconstruct semantic claims from storage bytes.
    ///
    /// # Errors
    /// Refuses a substituted command or oversized material before copying.
    pub fn from_maintenance(
        command: &Command,
        state: &Verified,
        produced_at: i64,
        delivery: Canonical,
    ) -> Result<Self, Refused> {
        command.check_maintenance(state)?;
        Ok(Self {
            output: Canonical::from_verified(state.output())?,
            proof: Canonical::from_verified(state.certificate())?,
            postings: state
                .postings()
                .iter()
                .map(|&(input, consumer)| Posting { input, consumer })
                .collect(),
            produced_at,
            delivery,
        })
    }

    fn matches_verified(
        &self,
        state: &Verified,
        delivery: &Canonical,
    ) -> bool {
        self.proof.bytes() == state.certificate() &&
            self.output.bytes() == state.output() &&
            self.delivery == *delivery &&
            self.postings
                .iter()
                .map(|p| (p.input, p.consumer))
                .eq(state.postings().iter().copied())
    }
}

/// Additional binding checks around an independent host authority.
/// The host remains responsible for complete historical and current rights,
/// origin signatures, production time and authentication of the input cut.
pub struct Maintenance<'a, A> {
    owner: &'a A,
    state: &'a Verified,
    delivery: &'a Canonical,
}

impl<'a, A: Authority> Maintenance<'a, A> {
    /// Pair an approved generation with the separately approved intent.
    pub fn new(
        owner: &'a A,
        state: &'a Verified,
        delivery: &'a Canonical,
    ) -> Self {
        Self {
            owner,
            state,
            delivery,
        }
    }
}

/// Live owner permit retaining the independently verified GOL generation.
pub struct MaintenancePermit<'a, G> {
    guard: G,
    state: &'a Verified,
    delivery: &'a Canonical,
}

impl<A: Authority> Authority for Maintenance<'_, A> {
    type Permit<'a>
        = MaintenancePermit<'a, A::Permit<'a>>
    where
        Self: 'a;

    fn admit<'a>(
        &'a self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<Self::Permit<'a>, Refused> {
        let guard = self.owner.admit(command, action)?;
        command.check_maintenance(self.state)?;
        if let Action::Activate(result) = action &&
            !result.matches_verified(self.state, self.delivery)
        {
            return Err(Refused);
        }
        Ok(MaintenancePermit {
            guard,
            state: self.state,
            delivery: self.delivery,
        })
    }
}

impl<G: Guard> Guard for MaintenancePermit<'_, G> {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool {
        if let Some(State::Active(receipt)) = observed &&
            !receipt.result.matches_verified(self.state, self.delivery)
        {
            return false;
        }
        self.guard.check(rights, stage, command, action, observed)
    }
}
