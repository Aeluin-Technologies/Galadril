//! Executable per-operation selection checks shared with Verus.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// Charge one nonnegative cost without saturation or intermediate overflow.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result.is_some() == (used + cost <= cap),
    match result {
        Some(next) => next == used + cost && used <= next && next <= cap,
        None => true,
    },
))]
pub(super) fn debit(used: u64, cost: u64, cap: u64) -> Option<u64> {
    if used > cap || cost > cap - used {
        None
    } else {
        Some(used + cost)
    }
}

#[cfg_attr(verus_keep_ghost, verus_verify)]
pub(super) enum Phase {
    Matching,
    Ready,
    Closed,
}

/// A single roster verification. Failure during matching, sealing or
/// settlement permanently closes the attempt.
#[cfg_attr(verus_keep_ghost, verus_verify)]
pub(super) struct Progress {
    pub(super) phase: Phase,
    pub(super) matched: u32,
    pub(super) control: bool,
}

#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
        result.phase is Matching,
        result.matched == 0,
        !result.control,
    ))]
pub(super) fn start() -> Progress {
    Progress {
        phase: Phase::Matching,
        matched: 0,
        control: false,
    }
}

/// Consume one owner slot, retaining the control witness across all
/// subsequent matches. A missing slot cannot be repaired by a later match.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (old(progress).phase is Matching && exact &&
        old(progress).matched == position && position < u32::MAX),
    result ==> final(progress).phase is Matching,
    result ==> final(progress).matched == old(progress).matched + 1,
    result ==> final(progress).control == (old(progress).control || control),
    !result ==> final(progress).phase is Closed,
))]
pub(super) fn advance(
    progress: &mut Progress,
    position: u32,
    exact: bool,
    control: bool,
) -> bool {
    if !matches!(progress.phase, Phase::Matching) ||
        !exact ||
        position != progress.matched ||
        position == u32::MAX
    {
        progress.phase = Phase::Closed;
        return false;
    }
    progress.matched += 1;
    progress.control |= control;
    true
}

/// Only a complete, controlled roster under the actual write and budget
/// decisions may enter the trusted staging callback.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (old(progress).phase is Matching && old(progress).control &&
        old(progress).matched == required && compatible && accounted),
    result ==> final(progress).phase is Ready,
    !result ==> final(progress).phase is Closed,
))]
pub(super) fn seal(
    progress: &mut Progress,
    required: u32,
    compatible: bool,
    accounted: bool,
) -> bool {
    let ready = matches!(progress.phase, Phase::Matching) &&
        progress.control &&
        progress.matched == required &&
        compatible &&
        accounted;
    progress.phase = if ready { Phase::Ready } else { Phase::Closed };
    ready
}

/// Private acceptance consumes the attempt even on fence refusal.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (old(progress).phase is Ready && fenced),
    final(progress).phase is Closed,
))]
pub(super) fn settle(progress: &mut Progress, fenced: bool) -> bool {
    let accepted = matches!(progress.phase, Phase::Ready) && fenced;
    progress.phase = Phase::Closed;
    accepted
}
