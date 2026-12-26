//! Scalar obligations for the production revision planner. The host must
//! atomically compare and install a fresh head under an exclusive lock.
use vstd::prelude::*;

#[path = "../src/domain/invariants.rs"]
mod invariants;
use invariants::{accepts, adjacent, contains, recorded_by};

/// The second transaction observes the first transaction's fresh identity.
/// Identity equality is modeled injectively over the three relevant handles.
#[verus_verify]
fn unique_successor(
    expected: u64,
    head: u64,
    fresh: u64,
    retired: bool,
    issued: bool,
) {
    let first = accepts(head == expected, retired, issued);
    let second = accepts(fresh == expected, false, false);
    proof! {
    assert(first && fresh!=head ==> !second);
    assert(issued || retired ==> !first);
    }
}

/// Two successive rows suffice for one step of the ordered selection fold.
/// No predecessor match can reverse selection of a recorded successor.
#[verus_verify]
fn replacement(
    old: u64,
    new: u64,
    cut: u64,
    point: i64,
    a: i64,
    b: i64,
    c: i64,
    d: i64,
    retired: bool,
) {
    let before = recorded_by(old, cut);
    let after = recorded_by(new, cut);
    let prior_match = contains(a, b, point);
    let current_match = contains(c, d, point);
    let selected = if after {
        !retired && current_match
    } else {
        before && prior_match
    };
    proof! {
    assert(old<new && old<=cut && cut<new ==> selected==prior_match);
    assert(new<=cut && (retired || point<c || point>=d) ==> !selected);
    assert(new<=cut && !retired && c<=point && point<d ==> selected);
    }
}

/// A covered prefix extended by one contiguous nonempty piece remains
/// disjoint and complete, including at the former exclusive endpoint.
#[verus_verify]
fn split_step(first: i64, cursor: i64, start: i64, end: i64, t: i64) {
    let valid = adjacent(cursor, start, end);
    let prefix = contains(first, cursor, t);
    let piece = contains(start, end, t);
    let extended = contains(first, end, t);
    proof! {
    assert(valid && first<=cursor ==> !(prefix && piece));
    assert(valid && first<=cursor ==> (extended == (prefix || piece)));
    assert(valid ==> cursor<end);
    }
}

fn main() {}
