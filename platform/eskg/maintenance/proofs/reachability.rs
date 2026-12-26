//! Abstract coverage of old and new postings. This proof assumes the
//! implementation supplies a complete edge relation and reaches closure.
use vstd::prelude::*;

verus! {

/// Every path in the union starting at a changed input ends in the dirty set.
proof fn path_coverage(
    old: Set<(nat, nat)>,
    new: Set<(nat, nat)>,
    dirty: Set<nat>,
    path: Seq<nat>,
    i: nat,
)
    requires
        i < path.len(),
        dirty.contains(path[0]),
        forall |u: nat, v: nat| dirty.contains(u)
            && (old.contains((u, v)) || new.contains((u, v))) ==> dirty.contains(v),
        forall |j: int| 0 < j < path.len() ==>
            old.contains((path[j-1], #[trigger] path[j])) || new.contains((path[j-1], path[j])),
    ensures
        dirty.contains(path[i as int]),
    decreases i,
{
    if i > 0 {
        path_coverage(old, new, dirty, path, (i - 1) as nat);
        assert(old.contains((path[i - 1], path[i as int]))
            || new.contains((path[i - 1], path[i as int])));
    }
}

/// A changed head moving into or out of a window must dirty that read.
/// The two memberships are combined before reasoning about multiplicity.
proof fn moved_occurrence(
    old_start: int, old_end: int, new_start: int, new_end: int,
    lower: int, upper: int, witness: int,
)
    requires
        lower <= witness < upper,
        old_start <= witness < old_end || new_start <= witness < new_end,
    ensures
        (old_start < upper && lower < old_end)
            || (new_start < upper && lower < new_end),
{
}

}

verus! {
/// Each member is an entire influence including both endpoints, dependency
/// kind, group, site and occurrence. Applying all withdrawals and then all
/// additions preserves unchanged alternatives and recovers the successor.
proof fn exact_repair<T>(prior:Set<T>, next:Set<T>)
    ensures
        prior.difference(prior.difference(next)).union(next.difference(prior)) =~= next,
        prior.difference(prior.difference(next)) =~= prior.intersect(next),
        prior.difference(next).disjoint(next.difference(prior)),
{
    assert forall |edge:T| prior.difference(next).contains(edge) implies
        !next.difference(prior).contains(edge) by {}
}
}

verus! {
/// The filter selects a single consumer, logical kind and group. Exact
/// restoration assumes complete old membership and a visit whenever any
/// member changes. A missed dirty consumer invalidates this premise.
proof fn grouped_repair<T>(old:Set<T>, next:Set<T>, group:Set<T>, visited:bool)
    requires !visited ==> old.intersect(group) =~= next.intersect(group),
    ensures ({
        let retained = old.intersect(group).difference(old.difference(next));
        let additions = next.difference(old).intersect(group);
        let repaired = if visited { retained.union(additions) } else { old.intersect(group) };
        &&& repaired =~= next.intersect(group)
        &&& (repaired =~= Set::<T>::empty()) == next.disjoint(group)
        &&& old.intersect(next).intersect(group).subset_of(repaired)
    }),
{
    let retained = old.intersect(group).difference(old.difference(next));
    let additions = next.difference(old).intersect(group);
    let repaired = if visited { retained.union(additions) } else { old.intersect(group) };
    assert(repaired =~= next.intersect(group));
    assert(old.intersect(next).intersect(group).subset_of(repaired));
    if repaired =~= Set::<T>::empty() {
        assert forall |x:T| next.contains(x) implies !group.contains(x) by {
            assert(!repaired.contains(x));
            assert(!next.intersect(group).contains(x));
        }
        assert(next.disjoint(group));
    }
    if next.disjoint(group) {
        assert(repaired =~= Set::<T>::empty());
    }
}
}
