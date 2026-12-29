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

/// Verification starts at genesis or repeats exactly one previously
/// verified row. Full windows strictly extend coverage without gaps.
#[verus_verify]
fn contiguous_checkpoint(prefix: usize, count: usize, i: usize) {
    if let Some(start) = invariants::window_start(prefix, count) {
        let size = count - start;
        let publish = invariants::full_window(size);
        proof! {
            assert(1 <= size && size <= 16);
            assert(prefix > 0 ==> start + 1 == prefix && prefix <= count);
            assert(publish ==> count > prefix);
            assert(publish ==> (if prefix == 0 { count == 16 } else { count == prefix + 15 }));
            assert(count == prefix ==> !publish);
            assert(prefix <= i < count ==> start <= i < count);
        }
    }
}

/// A structural anchor never changes the independently bounded prefix.
#[verus_verify]
fn custody_independent_of_checkpoint(prefix: usize, count: usize) {
    let replay = invariants::window_start(prefix, count);
    let custody = invariants::window_start(0, count);
    proof! {
        assert(custody.is_some() == (1 <= count <= 16));
        assert(replay.is_some() && count >= 17 ==> custody.is_none());
        assert(prefix > 0 && count >= prefix+16 ==> replay.is_none());
        assert(count < prefix ==> replay.is_none());
    }
}

verus! {

/// Every retained row has a unique position. Gaps between commits are legal.
spec fn ordered(commits: Seq<u64>) -> bool {
    forall |i:int, j:int| 0 <= i < j < commits.len() ==>
        #[trigger] commits[i] < #[trigger] commits[j]
}

/// Specify the result of partition_point independently of the search order.
spec fn closed_prefix(commits: Seq<u64>, cut: u64, end: int) -> bool {
    0 <= end <= commits.len() &&
    forall |i:int| 0 <= i < commits.len() ==>
        (i < end <==> #[trigger] commits[i] <= cut)
}

/// Reference search using the production comparator. The cut may be absent.
fn partition(commits: &[u64], cut: u64) -> (end: usize)
    requires ordered(commits@),
    ensures closed_prefix(commits@, cut, end as int),
{
    let mut lo: usize = 0;
    let mut hi = commits.len();
    while lo < hi
        invariant
            ordered(commits@),
            lo <= hi <= commits.len(),
            forall |i:int| 0 <= i < lo ==> #[trigger] commits@[i] <= cut,
            forall |i:int| hi <= i < commits.len() ==> #[trigger] commits@[i] > cut,
        decreases hi - lo,
    {
        let mid = lo + (hi - lo) / 2;
        if recorded_by(commits[mid], cut) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

/// The mask says whether each row is live and matches the phenomenon filter.
/// Tombstones and corrections outside the filter both set the bit to false.
spec fn selection(mask: Seq<bool>, end: int) -> Option<int> {
    if 0 < end <= mask.len() && mask[end - 1] { Some(end - 1) } else { None }
}

/// The commit interval of a replacement excludes every earlier row for
/// every mask. An inapplicable replacement yields no answer at that cut.
proof fn replacement_interval(
    commits: Seq<u64>, mask: Seq<bool>, cut: u64, end: int, replacement: int,
)
    requires
        closed_prefix(commits, cut, end),
        commits.len() == mask.len(),
        0 <= replacement < commits.len(),
        commits[replacement] <= cut,
        replacement + 1 == commits.len() || commits[replacement + 1] > cut,
    ensures
        end == replacement + 1,
        selection(mask, end) == (if mask[replacement] { Some(replacement) } else { None }),
{
    assert(replacement < end);
    if replacement + 1 < commits.len() {
        assert(commits[replacement + 1] > cut);
        assert(end <= replacement + 1);
    }
}

/// A later history may append any number of rows after a pinned cut.
/// The original line and its filter results must be immutable.
proof fn stable_cut(
    old: Seq<u64>, new: Seq<u64>, before: Seq<bool>, after: Seq<bool>,
    cut: u64, old_end: int, new_end: int,
)
    requires
        old.len() <= new.len(),
        old.len() == before.len(),
        new.len() == after.len(),
        forall |i:int| 0 <= i < old.len() ==> #[trigger] new[i] == old[i],
        forall |i:int| 0 <= i < old.len() ==> #[trigger] after[i] == before[i],
        forall |i:int| old.len() <= i < new.len() ==> #[trigger] new[i] > cut,
        closed_prefix(old, cut, old_end),
        closed_prefix(new, cut, new_end),
    ensures
        old_end == new_end,
        selection(before, old_end) == selection(after, new_end),
{
    if old_end < new_end {
        assert(new[old_end] <= cut);
        if old_end < old.len() {
            assert(old[old_end] > cut);
        }
    }
    if new_end < old_end {
        assert(old[new_end] <= cut);
        assert(new[new_end] > cut);
    }
    assert(old_end == new_end);
    if old_end > 0 {
        assert(after[old_end - 1] == before[old_end - 1]);
    }
}

}
