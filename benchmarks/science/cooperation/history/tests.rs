//! Historical selection and disclosure boundaries for the synthetic peer.

use eskg_core::{Kind, RightsAt};

use super::archive::pin;
use super::*;

#[test]
fn exact_wire_format_and_independent_digest() -> Result<(), Error> {
    let digest =
        "f6c999baee6e4fc3dea592999c0973b51d5499adf6cd166d8ae666953bd34159";
    assert_eq!(answer("3\t31\n")?, format!("3\t31\t{digest}\n"));
    for left in 0..=32 {
        for right in 0..=32 {
            let frame = format!("{left}\t{right}\n");
            let reply = answer(&frame)?;
            assert!(reply.starts_with(&format!("{left}\t{right}\t")));
        }
    }
    for malformed in [
        "",
        "3\t31",
        "3 31\n",
        "03\t31\n",
        "+1\t1\n",
        "33\t0\n",
        "0\t-1\n",
        "1\t1\t1\n",
        "1\t1\r\n",
        "1\t1\n\n",
    ] {
        assert!(answer(malformed).is_err());
    }
    Ok(())
}

#[test]
fn historical_origin_is_independent_of_future_corrections() -> Result<(), Error>
{
    let old = Counts::parse("3\t31\n")?;
    let new = Counts::parse("0\t7\n")?;
    let history = Archive::new(old, new)?;
    let alternate = Archive::new(old, Counts::parse("12\t20\n")?)?;
    let first = history.read(3, 1, None)?;
    assert_eq!(first, alternate.read(3, 1, None)?);
    assert_eq!(first.counts, old);
    let revised = history.read(5, 1, None)?;
    assert_eq!(revised.counts, new);
    assert_ne!(first, revised);
    let unchanged = Archive::new(old, old)?;
    assert_ne!(first, unchanged.read(5, 1, None)?);

    for origin in [0, 2, 4, 6, 7] {
        assert!(history.read(origin, 1, None).is_err());
    }
    for valid_at in [0, 2] {
        assert!(history.read(3, valid_at, None).is_err());
    }
    Ok(())
}

#[test]
fn either_policy_can_withhold_both_counts_and_their_successors()
-> Result<(), Error> {
    let history =
        Archive::new(Counts::parse("1\t2\n")?, Counts::parse("5\t6\n")?)?;
    for side in ["left", "right"] {
        let source = pin(Kind::Source, side, 1)?;
        let later = pin(Kind::Source, side, 2)?;
        for at in [RightsAt::Historical, RightsAt::Current] {
            for origin in [3, 5] {
                assert_eq!(
                    history.read(origin, 1, Some((at, &source))),
                    Err(Error::Denied)
                );
            }
            assert_eq!(
                history.read(3, 1, Some((at, &later)))?,
                history.read(3, 1, None)?
            );
            assert_eq!(
                history.read(5, 1, Some((at, &later))),
                Err(Error::Denied)
            );
        }
    }
    Ok(())
}
