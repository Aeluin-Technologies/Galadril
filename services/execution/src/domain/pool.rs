//! Ledger transitions are serialized and durably recorded before dispatch.
use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use super::invariants::{self, Phase, Profile};

const MAX_RECENT: usize = 4096;

#[derive(
    Clone, Copy, Debug, Default, Deserialize, Eq, PartialEq, Serialize,
)]
#[serde(deny_unknown_fields)]
pub(crate) struct Budget {
    pub cpu_millis: u64,
    pub memory_bytes: u64,
    pub scratch_bytes: u64,
}

impl Budget {
    /// Sum all resource dimensions without saturating an accounting error.
    fn add(self, other: Self) -> Option<Self> {
        Some(Self {
            cpu_millis: self.cpu_millis.checked_add(other.cpu_millis)?,
            memory_bytes: self.memory_bytes.checked_add(other.memory_bytes)?,
            scratch_bytes: self
                .scratch_bytes
                .checked_add(other.scratch_bytes)?,
        })
    }

    /// Keep the same unit order across all verified predicates.
    fn dimensions(self) -> (u64, u64, u64) {
        (self.cpu_millis, self.memory_bytes, self.scratch_bytes)
    }

    /// Check both the signed demand and the remaining physical capacity.
    fn fits(self, used: Self, capacity: Self, requested: Self) -> bool {
        invariants::fits_budget(
            used.dimensions(),
            capacity.dimensions(),
            requested.dimensions(),
            self.dimensions(),
        )
    }
}

impl TryFrom<&str> for Profile {
    type Error = anyhow::Error;

    /// Accept exact, versioned profile names without aliases or negotiation.
    fn try_from(value: &str) -> Result<Self> {
        match value {
            "verdict.v1" => Ok(Self::Verdict),
            "sealed.v1" => Ok(Self::Sealed),
            "workspace.v1" => Ok(Self::Workspace),
            _ => anyhow::bail!("Unapproved profile"),
        }
    }
}

/// One pre-provisioned runtime class in its own bounded cgroup.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Slot {
    pub name: String,
    pub service: String,
    pub profile: Profile,
    pub artifact: [u8; 32],
    pub budget: Budget,
}

/// Restrict identities that also select credential and socket paths.
fn identifier(value: &str) -> bool {
    (1..=128).contains(&value.len()) &&
        !matches!(value, "." | "..") &&
        value.bytes().all(|b| {
            b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_')
        })
}

impl Slot {
    /// Reject unsupported profile shapes and unbounded runtime classes.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            identifier(&self.name) &&
                identifier(&self.service) &&
                invariants::valid_layout(
                    self.profile,
                    self.budget.scratch_bytes
                ) &&
                self.artifact != [0; 32] &&
                self.budget.cpu_millis > 0 &&
                self.budget.memory_bytes > 0,
            "Invalid runtime slot"
        );
        Ok(())
    }

    /// Bind the exact reviewed program to its service and isolation class.
    fn matches(&self, claim: &Ticket) -> bool {
        self.service == claim.service &&
            self.profile == claim.profile &&
            self.artifact == claim.artifact
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Policy {
    pub per_service: usize,
    pub per_tenant: usize,
    pub capacity: Budget,
    pub slots: Vec<Slot>,
}

impl Policy {
    /// Check slot uniqueness and whether each fits the pool in isolation.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            (1..=128).contains(&self.slots.len()) &&
                self.per_service > 0 &&
                self.per_tenant > 0,
            "Invalid capacity"
        );
        let mut names = BTreeSet::new();
        for slot in &self.slots {
            slot.validate()?;
            ensure!(
                names.insert(&slot.name) &&
                    slot.budget.fits(
                        Budget::default(),
                        self.capacity,
                        self.capacity
                    ),
                "Duplicate or oversized slot"
            );
        }
        Ok(())
    }
}

/// An authenticated request, with no executable, environment or path controls.
#[derive(Clone)]
pub(crate) struct Ticket {
    pub id: Uuid,
    pub service: String,
    pub tenant: String,
    pub profile: Profile,
    pub artifact: [u8; 32],
    pub authorization: [u8; 32],
    pub input: [u8; 32],
    pub demand: Budget,
    pub expires: u64,
}

impl Ticket {
    /// Check authority shape and lifetime before touching the ledger.
    pub fn validate(&self, now: u64) -> Result<()> {
        ensure!(
            !self.id.is_nil() &&
                identifier(&self.tenant) &&
                identifier(&self.service) &&
                self.authorization != [0; 32] &&
                invariants::live(false, 0, now, self.expires),
            "Invalid or expired authority"
        );
        Ok(())
    }
}

#[derive(Clone, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Lease {
    phase: Phase,
    operation: Uuid,
    authorization: [u8; 32],
    expires: u64,
    demand: Budget,
    pub input: [u8; 32],
    pub id: Uuid,
    pub tenant: String,
    pub slot: Slot,
}

#[cfg(test)]
impl Lease {
    pub(crate) fn is_running(&self) -> bool {
        self.phase == Phase::Running
    }
}

#[derive(Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Termination {
    pub id: Uuid,
    pub reaped: bool,
    pub empty: bool,
    pub disposed: bool,
}

impl Termination {
    /// Validate a startup challenge without changing any reservation.
    pub(crate) fn confirm(self, operation: Uuid) -> Result<()> {
        ensure!(
            invariants::releasable(
                self.id == operation,
                self.reaped,
                self.empty,
                self.disposed
            ),
            "Unready slot"
        );
        Ok(())
    }
}

#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Ledger {
    pub active: BTreeMap<String, Lease>,
    recent: BTreeMap<Uuid, u64>,
    watermark: u64,
    revoked: BTreeSet<[u8; 32]>,
    closed: bool,
}

impl Ledger {
    /// Select a free class within all limits and remember the operation.
    pub fn reserve(
        &mut self,
        policy: &Policy,
        ticket: &Ticket,
        now: u64,
    ) -> Result<Lease> {
        ticket.validate(now)?;
        self.check_authority(ticket, now)?;
        self.recent.retain(|_, expires| *expires > now);
        ensure!(
            self.recent.len() < MAX_RECENT &&
                !self.recent.contains_key(&ticket.id) &&
                !self
                    .active
                    .values()
                    .any(|lease| lease.operation == ticket.id),
            "Duplicate or saturated journal"
        );

        let count = |predicate: &dyn Fn(&Lease) -> bool| {
            self.active.values().filter(|l| predicate(l)).count()
        };
        ensure!(
            invariants::vacancy(
                count(&|l| l.tenant == ticket.tenant),
                policy.per_tenant,
                count(&|l| l.slot.service == ticket.service),
                policy.per_service,
            ),
            "Concurrency limit"
        );
        let used = self
            .active
            .values()
            .try_fold(Budget::default(), |total, l| total.add(l.slot.budget))
            .context("Capacity overflow")?;
        let slot = policy
            .slots
            .iter()
            .filter(|s| {
                s.matches(ticket) &&
                    !self.active.contains_key(&s.name) &&
                    s.budget.fits(used, policy.capacity, ticket.demand)
            })
            .max_by_key(|s| {
                (
                    s.budget.cpu_millis,
                    s.budget.memory_bytes,
                    s.budget.scratch_bytes,
                )
            })
            .context("No suitable capacity")?;
        let lease = Lease {
            id: Uuid::new_v4(),
            phase: Phase::Reserved,
            operation: ticket.id,
            authorization: ticket.authorization,
            expires: ticket.expires,
            demand: ticket.demand,
            input: ticket.input,
            tenant: ticket.tenant.clone(),
            slot: slot.clone(),
        };
        self.watermark = now;
        self.recent.insert(ticket.id, ticket.expires);
        self.active.insert(slot.name.clone(), lease.clone());
        Ok(lease)
    }

    /// Reject clock rollback and monotonic denial records.
    pub fn check_authority(&self, ticket: &Ticket, now: u64) -> Result<()> {
        ensure!(
            invariants::live(
                self.closed || self.revoked.contains(&ticket.authorization),
                self.watermark,
                now,
                ticket.expires
            ),
            "Revoked or stale"
        );
        Ok(())
    }

    /// Accumulate effective denials and close admission if storage fills.
    pub fn deny(&mut self, values: &[[u8; 32]]) -> bool {
        if self.closed {
            return false;
        }
        let before = self.revoked.len();
        for value in values {
            self.revoked.insert(*value);
            self.closed = invariants::close_epoch(
                self.closed,
                self.revoked.len(),
                MAX_RECENT,
            );
            if self.closed {
                self.revoked.clear();
                return true;
            }
        }
        before != self.revoked.len()
    }

    /// Require the same live authority and all original reservation terms.
    pub fn begin(
        &mut self,
        lease: &Lease,
        ticket: &Ticket,
        now: u64,
    ) -> Result<()> {
        self.check_authority(ticket, now)?;
        let current = self
            .active
            .get_mut(&lease.slot.name)
            .context("Not reserved")?;
        let bound = current == lease &&
            current.operation == ticket.id &&
            current.authorization == ticket.authorization &&
            invariants::unchanged(
                halves(current.input),
                halves(ticket.input),
                current.demand.dimensions(),
                ticket.demand.dimensions(),
                current.expires,
                ticket.expires,
            ) &&
            invariants::authorized(
                halves(current.slot.artifact),
                halves(ticket.artifact),
                current.slot.service == ticket.service,
                current.tenant == ticket.tenant,
                current.slot.profile == ticket.profile,
            );
        ensure!(
            invariants::start(
                &mut current.phase,
                bound,
                self.revoked.contains(&ticket.authorization)
            ),
            "Dispatch rejected"
        );
        Ok(())
    }

    /// Retire exactly one matching generation after a complete proof.
    pub fn finish(&mut self, lease: &Lease, proof: Termination) -> Result<()> {
        let current = self
            .active
            .get_mut(&lease.slot.name)
            .context("Already retired")?;
        ensure!(
            current.id == lease.id &&
                current.slot == lease.slot &&
                current.tenant == lease.tenant,
            "Stale lease"
        );
        invariants::retire(&mut current.phase);
        ensure!(
            invariants::release(
                &mut current.phase,
                current.id.as_u128(),
                proof.id.as_u128(),
                proof.reaped,
                proof.empty,
                proof.disposed
            ),
            "Unconfirmed termination"
        );
        self.active.remove(&lease.slot.name);
        Ok(())
    }
}

/// Map the full digest into two lossless words for the proof predicate.
fn halves(digest: [u8; 32]) -> (u128, u128) {
    let (left, right) = digest.split_at(16);
    let mut hi = [0_u8; 16];
    let mut lo = [0_u8; 16];
    hi.copy_from_slice(left);
    lo.copy_from_slice(right);
    (u128::from_be_bytes(hi), u128::from_be_bytes(lo))
}
