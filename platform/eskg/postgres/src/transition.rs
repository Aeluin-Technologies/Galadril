//! Eligibility of an existing journal row under the locked frontier.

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
