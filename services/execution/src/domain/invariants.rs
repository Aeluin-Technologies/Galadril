//! Scalar reservation invariants shared with the Verus verifier.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Grant only positive, representable capacity for one dimension.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (requested > 0 && ceiling > 0 && used <= capacity &&
        used + (if requested < ceiling { requested } else { ceiling }) <= capacity),
    match result {
        Some(grant) => grant > 0 && grant <= requested && grant <= ceiling &&
            used + grant <= capacity && (grant == requested || grant == ceiling),
        None => true,
    },
))]
pub(super) fn allocate(
    used: u64,
    capacity: u64,
    requested: u64,
    ceiling: u64,
) -> Option<u64> {
    let grant = if requested < ceiling {
        requested
    } else {
        ceiling
    };
    if grant == 0 || used > capacity || grant > capacity - used {
        None
    } else {
        Some(grant)
    }
}

/// Require all exit evidence for exactly one supervisor generation.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (matching_incarnation && reaped && empty && disposed),
))]
pub(super) fn releasable(
    matching_incarnation: bool,
    reaped: bool,
    empty: bool,
    disposed: bool,
) -> bool {
    matching_incarnation && reaped && empty && disposed
}

/// Authorization is monotone. A previously observed revocation cannot be
/// undone by an older snapshot, even if its expiry has not been reached.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (!revoked && now >= watermark && expires > now && expires <= now + 120000),
))]
pub(super) fn live(
    revoked: bool,
    watermark: u64,
    now: u64,
    expires: u64,
) -> bool {
    !revoked && now >= watermark && expires > now && expires - now <= 120_000
}

/// A worker class cannot downsize its enforced limits after admission.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (ceiling>0 && requested>=ceiling && used+ceiling<=capacity),
))]
pub(super) fn fits(
    used: u64,
    capacity: u64,
    requested: u64,
    ceiling: u64,
) -> bool {
    match allocate(used, capacity, requested, ceiling) {
        Some(grant) => grant == ceiling,
        None => false,
    }
}

/// The two halves are an exact encoding of the 32-byte artifact pin.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (approved.0 == presented.0 && approved.1 == presented.1 &&
        service_matches && tenant_matches && profile_matches),
))]
pub(super) fn authorized(
    approved: (u128, u128),
    presented: (u128, u128),
    service_matches: bool,
    tenant_matches: bool,
    profile_matches: bool,
) -> bool {
    service_matches &&
        tenant_matches &&
        profile_matches &&
        approved.0 == presented.0 &&
        approved.1 == presented.1
}

/// Persisted phase plus an independent supervisor incarnation fence.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(
    not(verus_keep_ghost),
    derive(
        Clone,
        Copy,
        Debug,
        Eq,
        PartialEq,
        serde::Serialize,
        serde::Deserialize
    )
)]
pub(crate) enum Phase {
    Reserved,
    Running,
    Retiring,
    Released,
}

/// Consume the reservation once and only under live authorization.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == ((*old(phase)) is Reserved && authorized && !revoked),
    result ==> (*final(phase)) is Running,
    !result ==> (*final(phase)) == (*old(phase)),
))]
pub(super) fn start(
    phase: &mut Phase,
    authorized: bool,
    revoked: bool,
) -> bool {
    if matches!(*phase, Phase::Reserved) && authorized && !revoked {
        *phase = Phase::Running;
        true
    } else {
        false
    }
}

/// Close admission permanently for the retiring incarnation.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(ensures
    (*old(phase)) is Released ==> (*final(phase)) is Released,
    !((*old(phase)) is Released) ==> (*final(phase)) is Retiring,
))]
pub(super) fn retire(phase: &mut Phase) {
    if !matches!(*phase, Phase::Released) {
        *phase = Phase::Retiring;
    }
}

/// Record a single refund after a complete termination challenge.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == ((*old(phase)) is Retiring && incarnation == observed && reaped && empty && disposed),
    result ==> (*final(phase)) is Released,
    !result ==> (*final(phase)) == (*old(phase)),
))]
pub(super) fn release(
    phase: &mut Phase,
    incarnation: u128,
    observed: u128,
    reaped: bool,
    empty: bool,
    disposed: bool,
) -> bool {
    if matches!(*phase, Phase::Retiring) &&
        releasable(incarnation == observed, reaped, empty, disposed)
    {
        *phase = Phase::Released;
        true
    } else {
        false
    }
}

/// Reaching the revocation capacity is terminal for the current authority
/// epoch. Administrative recovery requires a fresh epoch and fresh keys.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (was_closed || observed > capacity),
))]
pub(super) fn close_epoch(
    was_closed: bool,
    observed: usize,
    capacity: usize,
) -> bool {
    was_closed || observed > capacity
}

/// The wire protocol admits exactly these three immutable profile versions.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(
    not(verus_keep_ghost),
    derive(
        Clone,
        Copy,
        Debug,
        Eq,
        PartialEq,
        serde::Serialize,
        serde::Deserialize
    )
)]
pub(crate) enum Profile {
    #[cfg_attr(not(verus_keep_ghost), serde(rename = "sealed.v1"))]
    Sealed,
    #[cfg_attr(not(verus_keep_ghost), serde(rename = "verdict.v1"))]
    Verdict,
    #[cfg_attr(not(verus_keep_ghost), serde(rename = "workspace.v1"))]
    Workspace,
}

/// Permit writable scratch only for a workspace binding.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == ((profile is Workspace) == (scratch > 0)),
))]
pub(super) fn valid_layout(profile: Profile, scratch: u64) -> bool {
    match profile {
        Profile::Workspace => scratch > 0,
        Profile::Sealed | Profile::Verdict => scratch == 0,
    }
}

/// A zero scratch grant still requires previously charged storage to fit.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (slot.0 > 0 && slot.1 > 0 &&
        slot.0 <= demand.0 && slot.1 <= demand.1 && slot.2 <= demand.2 &&
        used.0 + slot.0 <= limit.0 && used.1 + slot.1 <= limit.1 &&
        used.2 + slot.2 <= limit.2),
))]
pub(super) fn fits_budget(
    used: (u64, u64, u64),
    limit: (u64, u64, u64),
    demand: (u64, u64, u64),
    slot: (u64, u64, u64),
) -> bool {
    fits(used.0, limit.0, demand.0, slot.0) &&
        fits(used.1, limit.1, demand.1, slot.1) &&
        if slot.2 == 0 {
            used.2 <= limit.2
        } else {
            fits(used.2, limit.2, demand.2, slot.2)
        }
}

/// Check the two independent concurrency limits in the same transaction.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (tenant + 1 <= tenant_limit && service + 1 <= service_limit),
))]
pub(super) fn vacancy(
    tenant: usize,
    tenant_limit: usize,
    service: usize,
    service_limit: usize,
) -> bool {
    tenant < tenant_limit && service < service_limit
}

/// Bind the exact signed input and terms at both lifecycle transitions.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (original == input && reserved == demand && expiry == presented),
))]
pub(super) fn unchanged(
    original: (u128, u128),
    input: (u128, u128),
    reserved: (u64, u64, u64),
    demand: (u64, u64, u64),
    expiry: u64,
    presented: u64,
) -> bool {
    expiry == presented &&
        original.0 == input.0 &&
        original.1 == input.1 &&
        reserved.0 == demand.0 &&
        reserved.1 == demand.1 &&
        reserved.2 == demand.2
}

/// Versioned wall and output ceilings cannot be raised by deployment data.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (wall > 0 && (
        ((profile is Verdict) && wall <= 10 && output == 0) ||
        ((profile is Workspace) && wall <= 60 && 0 < output && output <= 16777216) ||
        ((profile is Sealed) && wall <= 120 && 0 < output && output <= 4194308))),
))]
pub(crate) fn bounded_runtime(
    profile: Profile,
    wall: u64,
    output: usize,
) -> bool {
    if wall == 0 {
        return false;
    }
    match profile {
        Profile::Verdict => wall <= 10 && output == 0,
        Profile::Workspace => wall <= 60 && output > 0 && output <= 16777216,
        Profile::Sealed => wall <= 120 && output > 0 && output <= 4194308,
    }
}
