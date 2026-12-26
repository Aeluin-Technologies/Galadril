use eskg_core::Error;

use super::{BlockStats, FRAME, TOKENS, line};

#[test]
fn exact_replay_reservations_cannot_be_reset_by_partitioning()
-> Result<(), Error> {
    let mut plan = BlockStats::reserve(30, 1, (1 << 23) - 1, 1, TOKENS / 32)?;
    assert_eq!(plan.tokens, TOKENS);
    assert_eq!(plan.query_limit(&"a".repeat(32), 1), Err(Error::Budget));
    assert_eq!(
        BlockStats::reserve(30, 1, 4, 1, TOKENS / 32 + 1).err(),
        Some(Error::Budget)
    );
    let mut plan = BlockStats::reserve(1, 1, FRAME - 1, 1, 0)?;
    assert_eq!(plan.query_limit("x", 1), Err(Error::Budget));
    assert_eq!(line(&"a".repeat(1 << 19)), Err(Error::Budget));
    assert_eq!(line("split\nline"), Err(Error::Budget));
    Ok(())
}
