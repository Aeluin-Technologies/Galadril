//! Verify production admission checks under authenticated owner premises.
use vstd::prelude::*;
#[path = "../src/invariants.rs"]
mod invariants;
use invariants::{advance, debit, seal, settle, start};
fn main() {}

/// Checked composition must equal mathematical addition even when the
/// two costs together exceed the machine word.
#[verus_verify]
fn aggregate(used: u64, a: u64, b: u64, cap: u64) {
    let first = debit(used, a, cap);
    let next = match first {
        Some(total) => debit(total, b, cap),
        None => None,
    };
    proof! {
        assert(next.is_some() == (used+a+b<=cap));
        assert(first.is_none() ==> next.is_none());
        assert(next.is_some() ==> next.unwrap()==used+a+b);
    }
}

/// A failed cumulative charge cannot be retried under a larger ceiling
/// or rescued by a later successful fence in this same attempt.
#[verus_verify]
fn budget_is_terminal(used: u64, cost: u64, cap: u64, fenced: bool) {
    let mut attempt = start();
    let matched = advance(&mut attempt, 0, true, true);
    let within = debit(used, cost, cap).is_some();
    let ready = seal(&mut attempt, 1, true, within);
    if !within {
        let reset = seal(&mut attempt, 1, true, true);
        proof! { assert(!reset); }
    }
    let accepted = settle(&mut attempt, fenced);
    proof! {
        assert(matched);
        assert(ready == (used + cost <= cap));
        assert(accepted == (used + cost <= cap && fenced));
    }
}

/// A completed prefix can cross the private fence exactly once and only
/// with its control witness, compatible sink and full budget.
#[verus_verify]
fn whole_roster(
    matched: u32,
    required: u32,
    control: bool,
    compatible: bool,
    budget: bool,
    fence: bool,
) {
    let mut p = invariants::Progress {
        phase: invariants::Phase::Matching,
        matched,
        control,
    };
    let staged = seal(&mut p, required, compatible, budget);
    let accepted = settle(&mut p, fence);
    let replay = settle(&mut p, true);
    let reopen = advance(&mut p, matched, true, true);
    proof! {
        assert(staged==(matched==required && control && compatible && budget));
        assert(accepted==(staged && fence));
        assert(!replay && !reopen);
    }
}

/// The induction step for a prefix of arbitrary length. A gap, duplicate
/// ordinal or changed site permanently prevents completion.
#[verus_verify]
fn missing_slot(
    matched: u32,
    position: u32,
    exact: bool,
    prior: bool,
    control: bool,
    required: u32,
) {
    let mut p = invariants::Progress {
        phase: invariants::Phase::Matching,
        matched,
        control: prior,
    };
    let valid = advance(&mut p, position, exact, control);
    let staged = seal(&mut p, required, true, true);
    let accepted = settle(&mut p, true);
    proof! {
        assert(valid == (position==matched && exact && matched<u32::MAX));
        assert(accepted == (valid && required==matched+1 && (prior || control)));
        assert((position!=matched || !exact) ==> !staged && !accepted);
    }
}

verus! {

// The trusted owner determines eligibility externally. Encode one cost
// component per raw occurrence and preserve multiplicity in the projection.
spec fn projection(raw: Seq<(bool, u64)>) -> Seq<u64>
    decreases raw.len(),
{
    if raw.len() == 0 {
        Seq::empty()
    } else {
        let p = projection(raw.drop_last());
        if raw.last().0 { p.push(raw.last().1) } else { p }
    }
}

spec fn total(costs: Seq<u64>) -> int
    decreases costs.len(),
{
    if costs.len() == 0 { 0 }
    else { total(costs.drop_last()) + costs.last() }
}

// Induct on the raw history even when an earlier debit exceeded the
// ceiling. Omitted elements cannot consume quota or clear exhaustion.
fn metered(raw: &[(bool, u64)], cap: u64) -> (result: Option<u64>)
    ensures
        result.is_some() == (total(projection(raw@)) <= cap),
        result.is_some() ==> result.unwrap() == total(projection(raw@)),
{
    let mut i: usize = 0;
    let mut counter = Some(0u64);
    while i < raw.len()
        invariant
            i <= raw.len(),
            counter.is_some() == (total(projection(raw@.take(i as int))) <= cap),
            counter.is_some() ==> counter.unwrap() == total(projection(raw@.take(i as int))),
        decreases raw.len() - i,
    {
        let item = raw[i];
        proof {
            let old = raw@.take(i as int);
            let next = raw@.take(i + 1);
            assert(next.drop_last() =~= old);
            assert(next.last() == item);
            if item.0 {
                let costs = projection(old);
                assert(costs.push(item.1).drop_last() =~= costs);
                assert(costs.push(item.1).last() == item.1);
                assert(total(projection(next)) == total(costs) + item.1);
            } else {
                assert(projection(next) == projection(old));
            }
        }
        if item.0 {
            if let Some(used) = counter {
                counter = debit(used, item.1, cap);
            }
        }
        i += 1;
    }
    proof { assert(raw@.take(i as int) =~= raw@); }
    counter
}

fn paired_omission(a: &[(bool, u64)], b: &[(bool, u64)], cap: u64)
    requires projection(a@) == projection(b@),
{
    let left = metered(a, cap);
    let right = metered(b, cap);
    assert(left == right);
}

}
