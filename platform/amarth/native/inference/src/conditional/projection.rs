//! Selection of one observed coordinate in a row-major joint distribution.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Keep exactly the rows matching this event. Domain validation establishes
/// positive widths and the checked product of trailing widths gives the stride.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result =>
    requires stride > 0, width > 0,
    ensures result == event(i as int, stride as int, width as int, value as int),
))]
pub fn selected(
    i: usize,
    stride: usize,
    width: usize,
    value: usize,
) -> bool {
    (i / stride) % width == value
}

#[cfg(verus_keep_ghost)]
verus! {
    use vstd::arithmetic::div_mod::{
        lemma_fundamental_div_mod, lemma_fundamental_div_mod_converse,
    };

    pub open spec fn event(i: int, s: int, w: int, v: int) -> bool {
        (i / s) % w == v
    }

    // k leading assignments, w levels, s trailing assignments. A retained
    // row j drops the observed coordinate. Its joint row restores that digit.
    spec fn restore(j: int, s: int, w: int, v: int) -> int {
        ((j / s) * w + v) * s + j % s
    }

    proof fn split(i: int, rows: int, s: int)
        requires s > 0, 0 <= i < rows * s,
        ensures
            0 <= i / s < rows,
            0 <= i % s < s,
            i == (i / s) * s + i % s,
    {
        lemma_fundamental_div_mod(i, s);
        let q = i / s;
        let r = i % s;
        assert(0 <= q < rows && i == q * s + r) by (nonlinear_arith)
            requires s > 0, 0 <= i < rows * s, i == s * q + r, 0 <= r < s;
    }

    proof fn join(q: int, r: int, rows: int, s: int)
        requires 0 <= q < rows, 0 <= r < s,
        ensures
            0 <= q * s + r < rows * s,
            (q * s + r) / s == q,
            (q * s + r) % s == r,
    {
        assert(0 <= q * s + r < rows * s) by (nonlinear_arith)
            requires 0 <= q < rows, 0 <= r < s;
        lemma_fundamental_div_mod_converse(q * s + r, s, q, r);
    }

    // Every projected row has a selected preimage in the joint.
    proof fn retained(j: int, k: int, s: int, w: int, v: int)
        requires s > 0, 0 <= v < w, 0 <= j < k * s,
        ensures
            0 <= restore(j, s, w, v) < (k * w) * s,
            event(restore(j, s, w, v), s, w, v),
    {
        split(j, k, s);
        join(j / s, v, k, w);
        join((j / s) * w + v, j % s, k * w, s);
    }

    // Conversely every selected cell occurs, even for an interior axis.
    proof fn complete(i: int, k: int, s: int, w: int, v: int)
        requires s > 0, 0 <= v < w, 0 <= i < (k * w) * s, event(i, s, w, v),
        ensures ({
            let j = ((i / s) / w) * s + i % s;
            0 <= j < k * s && restore(j, s, w, v) == i
        }),
    {
        split(i, k * w, s);
        split(i / s, k, w);
        join((i / s) / w, i % s, k, s);
    }

    // Strict monotonicity excludes both duplication and reordering.
    proof fn ordered(a: int, b: int, k: int, s: int, w: int, v: int)
        requires s > 0, 0 <= v < w, 0 <= a < b < k * s,
        ensures restore(a, s, w, v) < restore(b, s, w, v),
    {
        split(a, k, s);
        split(b, k, s);
        let x = a / s;
        let y = b / s;
        let r = a % s;
        let t = b % s;
        assert(x < y || (x == y && r < t)) by (nonlinear_arith)
            requires x * s + r < y * s + t, 0 <= r < s, 0 <= t < s;
        assert((x * w + v) * s + r < (y * w + v) * s + t) by (nonlinear_arith)
            requires x < y || (x == y && r < t), w > 0, 0 <= r < s, 0 <= t < s;
    }
}
