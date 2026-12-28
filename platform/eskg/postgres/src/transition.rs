//! Eligibility of an existing journal row under the locked frontier.

#[cfg(verus_keep_ghost)]
use vstd::prelude::*;

/// A pending row can occupy only the next position. A coupled transaction
/// either publishes it once or reconciles the exact settled frontier.
/// Standalone historical recovery keeps the original prefix semantics.
/// Digest, authority, pending successors and epoch are checked separately.
#[cfg_attr(verus_keep_ghost, verus_verify)]
#[cfg_attr(verus_keep_ghost, verus_spec(result => ensures
    result == (position > 0 &&
        (if pending { position == locked + 1 } else { position <= locked }) &&
        (!coupled || (pending == publishing && (pending || position == locked)))),
))]
pub(super) fn eligible(
    position: i64,
    locked: i64,
    pending: bool,
    coupled: bool,
    publishing: bool,
) -> bool {
    if position <= 0 || (coupled && pending != publishing) {
        return false;
    }
    if pending {
        position - 1 == locked
    } else if coupled {
        position == locked
    } else {
        position <= locked
    }
}

#[cfg(test)]
mod tests {
    use super::eligible;

    #[test]
    fn agree_with_exhaustive_transition_table() {
        for locked in [0_i64, 1, 2, i64::MAX - 1, i64::MAX] {
            for position in
                [i64::MIN, -1_i64, 0, 1, 2, 3, i64::MAX - 1, i64::MAX]
            {
                for pending in [false, true] {
                    for coupled in [false, true] {
                        for publishing in [false, true] {
                            let next = locked.checked_add(1) == Some(position);
                            let expected = match (coupled, pending, publishing)
                            {
                                (true, true, true) | (false, true, _) => next,
                                (true, false, false) => position == locked,
                                (false, false, _) => position <= locked,
                                _ => false,
                            };
                            assert_eq!(
                                eligible(
                                    position, locked, pending, coupled,
                                    publishing
                                ),
                                position > 0 && expected,
                                "position={position} locked={locked} pending={pending} coupled={coupled} publishing={publishing}"
                            );
                        }
                    }
                }
            }
        }
    }
}
