//! Scalar obligations over the exact SQLx adapter predicate. The database
//! and its owner supply a locked, monotonic frontier and authenticated rows.

use vstd::prelude::*;

#[path = "../src/transition.rs"]
mod transition;
use transition::eligible;

/// A second writer for the same position cannot succeed after the first
/// commit, even if a stale pending bit is presented at a later frontier.
#[verus_verify]
fn serialized_writers(
    position: i64,
    locked: i64,
    later: i64,
    pending: bool,
) {
    let first = eligible(position, locked, true, true, true);
    let second = eligible(position, later, pending, true, true);
    let read = eligible(position, later, pending, true, false);
    proof! {
        assert(first ==> 0 <= locked && locked < position);
        assert(first && later > locked ==> !second);
        assert(first && later > position ==> !read);
        assert(read ==> !pending && later == position);
        assert(!(read && second));
    }
}

/// Any current read or fresh write is also within the standalone bounds.
/// Standalone retries over a completed prefix cannot authorize a new effect.
#[verus_verify]
fn refinement(position: i64, locked: i64, pending: bool, publish: bool) {
    let ordinary = eligible(position, locked, pending, false, publish);
    let joint = eligible(position, locked, pending, true, publish);
    proof! {
        assert(joint ==> ordinary);
        assert(joint && publish ==> pending && position == locked + 1);
        assert(ordinary && !pending && publish ==> !joint);
        assert(joint && !publish ==> !pending && position == locked);
    }
}
