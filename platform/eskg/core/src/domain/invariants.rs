//! Scalar predicates shared with the Verus harness.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (matches_head && !retired && !issued),
))]
pub(super) fn accepts(
    matches_head: bool,
    retired: bool,
    issued: bool,
) -> bool {
    matches_head && !retired && !issued
}

#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (commit <= cut),
))]
pub(super) fn recorded_by(commit: u64, cut: u64) -> bool {
    commit <= cut
}

#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (start <= point && point < end),
))]
pub(super) fn contains(start: i64, end: i64, point: i64) -> bool {
    start <= point && point < end
}

#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (cursor == start && start < end),
))]
pub(super) fn adjacent(cursor: i64, start: i64, end: i64) -> bool {
    cursor == start && start < end
}

/// Compute the start of a bounded verification window, including its anchor.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (if prefix == 0 { count > 0 && count <= 16 }
        else { prefix <= count && count < prefix + 16 }),
    match result {
        Some(start) => start < count && count - start <= 16 &&
            (if prefix == 0 { start == 0 } else { start + 1 == prefix }),
        None => true,
    },
))]
pub(super) fn window_start(prefix: usize, count: usize) -> Option<usize> {
    let start = if prefix == 0 { 0 } else { prefix - 1 };
    if start < count && count - start <= 16 {
        Some(start)
    } else {
        None
    }
}

/// Only a full window can publish the next checkpoint.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures result == (length == 16)))]
pub(super) fn full_window(length: usize) -> bool {
    length == 16
}
