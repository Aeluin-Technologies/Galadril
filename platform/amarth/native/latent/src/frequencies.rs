//! Arithmetic shared by the finite-frame diagnostics and Verus.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Sum four binary joint counts without losing any high bits.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == a as int + b as int + c as int + d as int,
    result < 17179869184,
))]
pub fn total(a: u32, b: u32, c: u32, d: u32) -> u64 {
    a as u64 + b as u64 + c as u64 + d as u64
}

/// Compare cell fractions by exact cross multiplication on positive totals.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (x as int * b as int == y as int * a as int),
    result ==> a > 0 && b > 0 ==> ((x == 0) == (y == 0)),
))]
#[cfg_attr(verus_keep_ghost, verifier::nonlinear)]
pub fn equal_fraction(x: u32, a: u64, y: u32, b: u64) -> bool {
    (x as u128) * (b as u128) == (y as u128) * (a as u128)
}
