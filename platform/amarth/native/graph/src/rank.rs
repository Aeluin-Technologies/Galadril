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
