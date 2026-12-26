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

#[test]
fn bounded_families_fail_on_lost_precision_and_oversize_inputs()
-> Result<(), Error> {
    assert_eq!(compare(std::iter::empty(), 1), Err(Error::Budget));
    assert_eq!(
        compare(std::iter::repeat_n((0.0, 1.0), 513), 1),
        Err(Error::Budget)
    );
    assert_eq!(
        compare([(f64::MAX, 0.0), (-f64::MAX, 0.0)].into_iter(), 1),
        Err(Error::InvalidValue)
    );
    let large = compare(std::iter::repeat_n((0.0, 1.0), 512), 32)?;
    assert_eq!(large.shift.adjusted_p, 624.0 * 2.0_f64.powi(-511));
    assert_eq!(
        sensitivity(f64::MAX, 1.0, f64::MAX),
        Err(Error::InvalidValue)
    );
    Ok(())
}
