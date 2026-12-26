//! Scalar admission and work bounds plus a mathematical mass lemma.
use vstd::prelude::*;

#[path = "../src/kernel.rs"]
mod kernel;

#[verus_verify]
fn absent_endpoint_never_enters(
    source: usize,
    target: usize,
    evidence: usize,
    n: usize,
) {
    let ok = kernel::admitted(source, target, evidence, n);
    proof! {
        assert(ok ==> source < n && target < n && evidence < n);
        assert(source == n || target == n || evidence == n ==> !ok);
    }
}

#[verus_verify]
fn final_residual_is_charged(budget: usize, n: usize, m: usize) {
    if let Some(after) = kernel::reserve(budget, n, m) {
        if let Some(left) = kernel::reserve(after, n, m) {
            proof! { assert(left + 2*(n+m) == budget); }
        }
    }
}

verus! {
/// With a common denominator d, normalized rows route d times the
/// non-dangling mass, and the seed distribution returns all dangling mass.
/// This identity is about exact arithmetic, not binary64 error.
proof fn exact_normalized_mass(d:int,restart:int,routed:int,dangling:int)
    requires d > 0, 0 < restart <= d, 0 <= dangling <= d, routed == d*(d-dangling),
    ensures restart*d*d + (d-restart)*(routed+d*dangling) == d*d*d,
{
    assert(restart*d*d + (d-restart)*(d*(d-dangling)+d*dangling) == d*d*d)
        by(nonlinear_arith);
}
}
