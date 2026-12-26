use super::*;

#[test]
fn an_authenticated_scalar_must_fit_both_ports() -> Result<(), Refused> {
    let producer = Bounds::new(0, 5).ok_or(Refused)?;
    let consumer = Bounds::new(0, 10).ok_or(Refused)?;
    assert!(consumer.covers(producer));
    assert_eq!(check_scalar(8, producer, consumer), Err(Refused));
    assert_eq!(check_scalar(5, producer, consumer), Ok(()));
    Ok(())
}

#[test]
fn debit_matches_wide_integer_oracle() {
    use crate::invariants::debit;
    let sample = [
        0,
        1,
        2,
        7,
        u64::MAX / 2,
        u64::MAX / 2 + 1,
        u64::MAX - 1,
        u64::MAX,
    ];
    for used in sample {
        for cost in sample {
            for cap in sample {
                let amount = u128::from(used) + u128::from(cost);
                let oracle = u64::try_from(amount).ok().filter(|v| *v <= cap);
                assert_eq!(debit(used, cost, cap), oracle);
            }
        }
    }
}

#[test]
fn every_failed_gate_consumes_the_attempt() {
    use crate::invariants::{advance, seal, settle, start};
    for mask in 0..64 {
        let mut progress = start();
        let matched = advance(&mut progress, 0, mask & 1 != 0, mask & 2 != 0);
        let count = if mask & 4 == 0 { 2 } else { 1 };
        let staged = seal(&mut progress, count, mask & 8 != 0, mask & 16 != 0);
        let accepted = settle(&mut progress, mask & 32 != 0);
        assert_eq!(matched, mask & 1 != 0);
        assert_eq!(staged, mask & 31 == 31);
        assert_eq!(accepted, mask == 63);
        assert!(!settle(&mut progress, true));
        assert!(!advance(&mut progress, 1, true, true));
        assert!(!seal(&mut progress, 1, true, true));
    }
}
