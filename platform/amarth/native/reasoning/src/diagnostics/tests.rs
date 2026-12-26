//! Counterexamples to causal interpretation of a residual.

use super::*;

#[test]
fn sensor_offset_is_only_a_discrepancy() -> Result<(), Error> {
    let source = (0..20).map(|i| if i % 2 == 0 { -1.0 } else { 1.0 });
    let report = compare(source.map(|x| (x, x + 3.0)), 1)?;
    assert_eq!(report.status, Status::Discrepancy);
    assert_eq!(report.shift.adjusted_p, 8.0 / 1_048_576.0);
    assert!(report.reference.bias.abs() < f64::EPSILON);
    assert!((report.challenge.bias - 3.0).abs() < 1e-14);
    Ok(())
}

#[test]
fn insufficient_pairs_do_not_confirm_invariance() -> Result<(), Error> {
    for n in 1..8 {
        assert_eq!(
            compare((0..n).map(|_| (0.0, 1.0)), 1)?.status,
            Status::Underpowered
        );
    }
    Ok(())
}

#[test]
fn paired_sign_p_values_match_exhaustive_fair_coins() {
    for n in 1..=12_u32 {
        for k in 0..=n {
            let extreme = (0_u32..(1 << n))
                .filter(|x| {
                    let heads = x.count_ones();
                    heads.abs_diff(n - heads) >= k.abs_diff(n - k)
                })
                .count();
            assert_eq!(
                sign_probability(k, n - k) * f64::from(1_u32 << n),
                extreme as f64
            );
        }
    }
}

#[test]
fn confounding_interval_can_erase_a_positive_association() -> Result<(), Error>
{
    assert_eq!(sensitivity(1.0, 0.5, 3.0)?, (-0.5, 2.5));
    assert_eq!(sensitivity(1.0, 1.01, 3.0), Err(Error::InvalidValue));
    Ok(())
}
