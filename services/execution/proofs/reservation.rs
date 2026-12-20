//! Check the production functions with the repository's pinned Verus release.
use vstd::prelude::*;

#[path = "../src/domain/invariants.rs"]
mod invariants;
use invariants::{Phase, authorized, fits, live, release, retire, start};

#[verus_verify]
fn cannot_reopen_or_refund_twice(
    identity: u128,
    other: u128,
    reaped: bool,
    empty: bool,
    disposed: bool,
) {
    let mut phase = Phase::Reserved;
    let began = start(&mut phase, true, false);
    let premature = release(&mut phase, identity, identity, true, true, true);
    retire(&mut phase);
    let first = release(&mut phase, identity, other, reaped, empty, disposed);
    let resumed = start(&mut phase, true, false);
    retire(&mut phase);
    let second = release(&mut phase, identity, identity, true, true, true);
    proof! {
        assert(began && !premature && !resumed);
        assert(first ==> !second);
        assert(first ==> identity == other && reaped && empty && disposed);
        assert(first || second);
    }
}

#[verus_verify]
fn no_stale_authority(now: u64, expiry: u64, watermark: u64, revoked: bool) {
    let admissible = live(revoked, watermark, now, expiry);
    let mut phase = Phase::Reserved;
    let began = start(&mut phase, admissible, revoked);
    proof! {
        assert(began ==> !revoked && expiry > now && now >= watermark);
    }
}

#[verus_verify]
fn concurrent_capacity(used: u64, capacity: u64, a: u64, b: u64) {
    if fits(used, capacity, a, a) {
        let next = used + a;
        if fits(next, capacity, b, b) {
            proof! { assert(used+a+b<=capacity); }
        }
    }
}

#[verus_verify]
fn scoped_dispatch(
    approved: (u128, u128),
    artifact: (u128, u128),
    same_service: bool,
    same_tenant: bool,
    same_profile: bool,
    revoked: bool,
) {
    let mut phase = Phase::Reserved;
    let bound = authorized(
        approved,
        artifact,
        same_service,
        same_tenant,
        same_profile,
    );
    let admitted = start(&mut phase, bound, revoked);
    let duplicate = start(&mut phase, bound, revoked);
    proof! {
        assert(admitted ==> approved == artifact && same_service && same_tenant && same_profile && !revoked);
        assert(!duplicate);
        assert(!admitted ==> phase is Reserved);
    }
}

#[verus_verify]
fn no_dimension_can_borrow_another(
    used: (u64, u64, u64),
    limit: (u64, u64, u64),
    demand: (u64, u64, u64),
    slot: (u64, u64, u64),
) {
    if invariants::fits_budget(used, limit, demand, slot) {
        proof! {
            assert(used.0 + slot.0 <= limit.0 && slot.0 <= demand.0);
            assert(used.1 + slot.1 <= limit.1 && slot.1 <= demand.1);
            assert(used.2 + slot.2 <= limit.2 && slot.2 <= demand.2);
        }
    }
}

#[verus_verify]
fn stale_fence_cannot_retire_reused_slot(first: u128, next: u128) {
    let mut old = Phase::Running;
    retire(&mut old);
    let released = release(&mut old, first, first, true, true, true);
    let mut new = Phase::Reserved;
    let started = start(&mut new, true, false);
    retire(&mut new);
    let stale = release(&mut new, next, first, true, true, true);
    proof! {
        assert(released && started);
        assert(first != next ==> !stale && new is Retiring);
    }
}

#[verus_verify]
fn overflow_and_snapshot_rollback(
    seen: usize,
    later: usize,
    cap: usize,
    now: u64,
    expiry: u64,
    denied: bool,
) {
    let closed = invariants::close_epoch(false, seen, cap);
    let next = invariants::close_epoch(closed, later, cap);
    let admitted = live(next || denied, 0, now, expiry);
    proof! {
        assert(seen>cap ==> next);
        assert(admitted ==> !denied && seen <= cap && later <= cap);
    }
}

#[verus_verify]
fn sealed_and_verdict_never_grant_writable_storage(scratch: u64) {
    let sealed =
        invariants::valid_layout(invariants::Profile::Sealed, scratch);
    let verdict =
        invariants::valid_layout(invariants::Profile::Verdict, scratch);
    let workspace =
        invariants::valid_layout(invariants::Profile::Workspace, scratch);
    proof! {
        assert((sealed || verdict) ==> scratch==0 && !workspace);
        assert(workspace ==> scratch>0 && !sealed && !verdict);
        assert(sealed==verdict);
    }
}

#[verus_verify]
fn demand_substitution_cannot_authorize_start(
    original: (u128, u128),
    input: (u128, u128),
    reserved: (u64, u64, u64),
    demand: (u64, u64, u64),
    expiry: u64,
    presented: u64,
    revoked: bool,
) {
    let mut phase = Phase::Reserved;
    let unchanged = invariants::unchanged(
        original, input, reserved, demand, expiry, presented,
    );
    let began = start(&mut phase, unchanged, revoked);
    proof! {
        assert(began ==> original == input && reserved == demand && expiry == presented && !revoked);
        assert(!began ==> phase is Reserved);
    }
}

#[verus_verify]
fn shared_service_and_tenant_limits(
    tenant: usize,
    tenant_limit: usize,
    service: usize,
    service_limit: usize,
    same_tenant: bool,
    same_service: bool,
) {
    if invariants::vacancy(tenant, tenant_limit, service, service_limit) {
        let next_tenant = if same_tenant { tenant + 1 } else { tenant };
        let next_service = if same_service { service + 1 } else { service };
        if invariants::vacancy(
            next_tenant,
            tenant_limit,
            next_service,
            service_limit,
        ) {
            proof! {
                assert(next_tenant+1 <= tenant_limit && next_service+1 <= service_limit);
                assert(same_tenant ==> tenant+2 <= tenant_limit);
                assert(same_service ==> service+2 <= service_limit);
            }
        }
    }
}

/// No wall or output value can turn a silent verdict into a data channel.
#[verus_verify]
fn output_bound_is_profile_specific(wall: u64, output: usize) {
    let verdict = invariants::bounded_runtime(
        invariants::Profile::Verdict,
        wall,
        output,
    );
    let sealed =
        invariants::bounded_runtime(invariants::Profile::Sealed, wall, output);
    let workspace = invariants::bounded_runtime(
        invariants::Profile::Workspace,
        wall,
        output,
    );
    proof! {
        assert(verdict ==> output==0 && !sealed && !workspace);
        assert(sealed ==> 0<output && output<=4194308);
        assert(workspace ==> output<=16777216 && wall<=60);
        assert(verdict || sealed || workspace ==> 0<wall && wall<=120);
    }
}

fn main() {}
