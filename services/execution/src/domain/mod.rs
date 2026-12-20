//! Exclusive native slots and durable, single-use reservations.
mod invariants;
mod pool;
#[cfg(test)]
mod tests;

pub(crate) use invariants::{Profile, bounded_runtime};
pub(crate) use pool::{
    Budget, Lease, Ledger, Policy, Slot, Termination, Ticket,
};
