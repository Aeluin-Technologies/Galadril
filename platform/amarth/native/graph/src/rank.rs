//! Scalar certificate predicate shared with the Verus verifier.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Both endpoints must have valid ranks and every arrow must increase rank.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (parent < child && parent < count && child < count),
))]
pub fn advances(parent: usize, child: usize, count: usize) -> bool {
    parent < child && child < count
}

#[cfg(verus_keep_ghost)]
verus! {
    /// Every nonempty path following verified arrows has distinct endpoints.
    proof fn increasing_path(ranks: Seq<usize>, end: int, n: usize)
        requires
            0 < end < ranks.len(),
            forall |i:int| 0 <= i < end ==> #[trigger] ranks[i] < ranks[i+1] && ranks[i+1] < n,
        ensures
            ranks[0] < ranks[end],
            ranks[0] != ranks[end],
            ranks[end] < n,
        decreases end,
    {
        assert(ranks[end-1] < ranks[end] && ranks[end] < n);
        if end > 1 {
            increasing_path(ranks,end-1,n);
        }
    }
}

/// Resolve a conditioning subset in one of the bounded signature rows.
/// The guards cover all 28 pairs and 64 subsets at eight vertices.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (pair < 28 && width <= 64 && subset < width),
    match result {
        Some(i) => i == pair * width + subset &&
            pair * width <= i && i < (pair + 1) * width && i < 1792,
        None => true,
    },
))]
pub fn signature_index(
    pair: usize,
    width: usize,
    subset: usize,
) -> Option<usize> {
    if pair >= 28 || width > 64 || subset >= width {
        return None;
    }
    #[cfg(verus_keep_ghost)]
    proof! {
        assert(pair * width <= 27 * 64) by(nonlinear_arith)
            requires pair <= 27, width <= 64;
        assert((pair + 1) * width == pair * width + width) by(nonlinear_arith);
    }
    Some(pair * width + subset)
}
