//! Scalar obligations shared with Verus.
#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Require one contiguous, non-wrapping projection step.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (after == before + 1),
))]
pub fn contiguous(before: u64, after: u64) -> bool {
    after > before && after - before == 1
}

/// Consolidate one selector's removals and insertions without losing
/// occurrences.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (removed <= current && current - removed + added <= u64::MAX),
    match result {
        Some(n) => n == current - removed + added,
        None => true,
    },
))]
pub fn consolidate(current: u64, removed: u64, added: u64) -> Option<u64> {
    if removed > current || added > u64::MAX - (current - removed) {
        None
    } else {
        Some((current - removed) + added)
    }
}
