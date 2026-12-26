//! Counterexamples for representation recovery and single-factor restrictions.
use super::*;

#[test]
fn observational_equivalence_does_not_name_a_coordinate() {
    // Orthogonal change of basis leaves B B' unchanged but changes the
    // response to a unit shift in the first coordinate.
    let original = [1.0_f64, 0.0];
    let rotated = [0.6_f64, 0.8];
    let variance = |[x, y]: [f64; 2]| x * x + y * y;
    assert_eq!(variance(original), variance(rotated));
    let [a, _] = original;
    let [b, _] = rotated;
    assert_ne!(a, b);
    for ambiguity in [
        Recovery::Block,
        Recovery::PermutationAndScale,
        Recovery::Sign,
    ] {
        assert_eq!(ambiguity.coordinate(), Coordinate::Ambiguous);
    }
    for h in -10_i32..=10 {
        assert_eq!(h.pow(2), (-h).pow(2));
    }
}

#[test]
fn null_tetrads_cannot_rescue_weak_or_duplicate_measurements() {
    for value in [0.0, 0.01, -0.01] {
        assert_eq!(
            diagnose([value; 3], Some([value; 3]), 0.01),
            Ok(FactorCheck::Weak)
        );
    }
    assert_eq!(
        diagnose([1.; 3], Some([1.; 3]), 0.),
        Ok(FactorCheck::Degenerate)
    );
    assert_eq!(
        diagnose([0.3; 3], Some([0.3, 0.3, 0.5]), 0.001),
        Ok(FactorCheck::TetradViolation)
    );
}

#[test]
fn signed_factor_loadings_recover_only_squares() -> Result<(), Error> {
    for a in [-0.75, -0.5, 0.25, 0.5] {
        for b in [-0.25, 0.5] {
            for c in [-0.5, 0.75] {
                for d in [-0.5, 0.25] {
                    let result = diagnose(
                        [a * b, a * c, b * c],
                        Some([a * d, b * d, c * d]),
                        0.,
                    )?;
                    assert_eq!(
                        result,
                        FactorCheck::Compatible {
                            squares: [a * a, b * b, c * c],
                            fourth: Some(d * d)
                        }
                    );
                }
            }
        }
    }
    Ok(())
}

#[test]
fn sampling_uncertainty_can_prevent_refutation() -> Result<(), Error> {
    assert_eq!(
        diagnose([0.6, 0.6, 0.35], None, 0.)?,
        FactorCheck::ImpossibleLoading
    );
    assert_eq!(
        diagnose([0.6, 0.6, 0.35], None, 0.02)?,
        FactorCheck::Unresolved
    );
    assert_eq!(
        diagnose([0.1, 0.2, -0.1], None, 0.)?,
        FactorCheck::ImpossibleLoading
    );
    assert!(matches!(
        diagnose([0.3; 3], Some([0.3, 0.3, 0.5]), 0.1)?,
        FactorCheck::Compatible { .. }
    ));
    assert!(matches!(
        diagnose([0.25; 3], None, 0.)?,
        FactorCheck::Compatible { fourth: None, .. }
    ));
    Ok(())
}

#[test]
fn infeasible_moments_are_input_errors() {
    for impossible in [f64::NAN, f64::INFINITY, 1.1, -1.2] {
        assert_eq!(
            diagnose([0.3; 3], Some([0.2, 0.3, impossible]), 0.),
            Err(Error::InvalidNumber)
        );
    }
    assert_eq!(diagnose([0.25; 3], None, -0.01), Err(Error::InvalidNumber));
    assert_eq!(
        diagnose([-0.4; 3], Some([-0.4; 3]), 0.),
        Err(Error::InvalidMatrix)
    );
    assert_eq!(diagnose([1., 1., -1.], None, 0.), Err(Error::InvalidMatrix));
}

#[test]
fn independent_standards_distinguish_offset_and_gain_changes()
-> Result<(), Error> {
    for (second, gain, offset) in [
        ([1., 3.], false, false),
        ([2., 4.], false, true),
        ([1., 4.], true, false),
        ([1.01, 3.01], false, false),
        ([2., 5.], true, true),
    ] {
        let first = [1., 3.];
        let expected = Drift { gain, offset };
        assert_eq!(compare_calibration(first, second, 0.02)?, expected);
        assert_eq!(compare_calibration(second, first, 0.02)?, expected);
    }
    assert_eq!(
        compare_calibration([0., f64::NAN], [1., 2.], 0.),
        Err(Error::InvalidNumber)
    );
    Ok(())
}

#[test]
fn tiny_nonzero_tetrads_still_use_relative_precision() {
    let r = 1e-8;
    assert_eq!(
        diagnose([r; 3], Some([r, r, 2. * r]), 0.),
        Ok(FactorCheck::TetradViolation)
    );
}
