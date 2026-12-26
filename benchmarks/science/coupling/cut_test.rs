//! Offline paired validation of complete LI partitions in native Amarth.
#![forbid(unsafe_code)]

#[test]
fn rejects_partial_or_unmanifested_support() {
    assert!(tape::read("li-cut-fixture-v1\n").is_err());
}

type Test<T> = Result<T, Box<dyn std::error::Error>>;
const RAW: &str = include_str!("li-cut.txt");
mod pool;
mod study;
mod tape;

#[test]
fn actual_paired_tape_has_exact_support() -> Test<()> {
    let [old, new] = tape::read(RAW)?;
    for (run, count) in [(&old, 771), (&new, 279)] {
        assert_eq!(run.draws.iter().filter(|d| d.first()).count(), count);
    }
    assert!(
        old.draws
            .iter()
            .zip(new.draws)
            .all(|(a, b)| a.first() || !b.first())
    );
    for (needle, change) in [
        ("X2", "X1"),
        (" 2 g2 1", " 2 g2 0"),
        ("0.75", "NaN"),
        ("0101", "0110"),
        ("0110", "0001"),
        ("draw 0 0101", "draw 0 0110"),
        ("draw 1 ", "draw 0 "),
        (" 0 local", " 1 local"),
        ("1e-12 0", "1e-12 1"),
        ("0.0009765625", "0.5"),
    ] {
        let altered = RAW.replacen(needle, change, 1);
        assert_ne!(altered, RAW);
        assert!(tape::read(&altered).is_err());
    }
    assert!(tape::read(RAW.trim_end()).is_err());
    assert!(tape::read(&format!("{RAW}\n")).is_err());
    Ok(())
}

use pool::{ResultKind, Summary, evaluate};
use study::{Challenge, Scenario};

fn close(value: f64, expected: f64) {
    assert!((value - expected).abs() < 1e-12, "{value} != {expected}");
}

#[test]
fn cut_preserves_identity_distribution_but_changes_the_response() -> Test<()> {
    let runs = tape::read(RAW)?;
    for (run, numerator) in runs.iter().zip([19, 17]) {
        let original = evaluate(run, Scenario::default(), Challenge::None)?;
        let swapped =
            evaluate(run, Scenario::swapped(), Challenge::None)?.complete()?;
        let Summary {
            risks: [a, b],
            mean,
            within,
            between,
            empirical,
            mc_se,
        } = original.complete()?;
        close(a, 5.0 / 9.0);
        close(b, 4.0 / 9.0);
        close(mean, f64::from(numerator) / 36.0);
        close(within, 20.0 / 81.0);
        close(between, 1.0 / 432.0);
        close(within + between, mean * (1.0 - mean));
        close(mc_se, (1.0_f64 / (432.0 * 1024.0)).sqrt());
        close(mean + swapped.mean, 1.0);
        close(empirical + swapped.empirical, 1.0);
        let count = if run.revision == 1 { 771.0 } else { 279.0 };
        close(empirical, (4.0 + count / 1024.0) / 9.0);
        println!(
            "revision={} exact={mean:.12} empirical={empirical:.12} signed_error={:.12} iid_reference_se={mc_se:.12} within={within:.12} between={between:.12}",
            run.revision,
            empirical - mean
        );
    }
    assert_eq!(runs, tape::read(RAW)?);
    Ok(())
}

#[test]
fn an_unresolved_positive_branch_never_disappears() -> Test<()> {
    for (run, mass) in tape::read(RAW)?.iter().zip([1, 3]) {
        for challenge in [
            Challenge::Bow,
            Challenge::ChangeArm,
            Challenge::ChangePopulation,
            Challenge::NoSupport,
        ] {
            assert_eq!(
                evaluate(run, Scenario::default(), challenge)?,
                ResultKind::Unresolved { quarters: mass }
            );
        }
        for challenge in [
            Challenge::Revoke,
            Challenge::WithdrawExclusion,
            Challenge::Feedback,
            Challenge::Stale,
        ] {
            assert!(evaluate(run, Scenario::default(), challenge).is_err());
        }
    }
    Ok(())
}

#[test]
fn obstruction_is_a_verified_scientific_failure_not_a_failed_owner_check()
-> Test<()> {
    use amarth_cohort::Disposition;
    for run in tape::read(RAW)? {
        let crossed = |challenge| {
            study::Binding::new(
                &run,
                tape::Matching::Crossed,
                Scenario::default(),
                challenge,
            )?
            .evaluate()
        };
        assert_eq!(crossed(Challenge::Bow)?, Disposition::Obstructed);
        assert_eq!(
            crossed(Challenge::NoSupport)?,
            Disposition::IdentifiedWithoutSupport
        );
        for changed in [Challenge::ChangePopulation, Challenge::ChangeArm] {
            assert!(matches!(crossed(changed)?, Disposition::Distribution(_)));
        }
    }
    Ok(())
}
