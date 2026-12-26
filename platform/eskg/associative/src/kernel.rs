//! Scalar guards checked by the Verus harness.
#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Missing addresses use the sentinel n, outside the admitted interval.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (source < n && target < n && evidence < n),
))]
pub(crate) fn admitted(
    source: usize,
    target: usize,
    evidence: usize,
    n: usize,
) -> bool {
    source < n && target < n && evidence < n
}

/// Reserve a complete residual evaluation without summing machine counts.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (vertices + arcs <= remaining),
    match result {
        Some(after) => after + vertices + arcs == remaining,
        None => true,
    },
))]
pub(crate) fn reserve(
    remaining: usize,
    vertices: usize,
    arcs: usize,
) -> Option<usize> {
    if vertices > remaining || arcs > remaining - vertices {
        None
    } else {
        Some(remaining - vertices - arcs)
    }
}
