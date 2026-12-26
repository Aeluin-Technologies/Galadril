//! Exact support first, paired draws only for Monte Carlo diagnostics.

use amarth_cohort::Disposition;

use crate::Test;
use crate::study::{Binding, Challenge, Scenario, Target};
use crate::tape::{Matching, Run};

#[derive(Debug, PartialEq)]
pub struct Summary {
    pub risks: [f64; 2],
    pub mean: f64,
    pub within: f64,
    pub between: f64,
    pub empirical: f64,
    pub mc_se: f64,
}

#[derive(Debug, PartialEq)]
pub enum ResultKind {
    Complete(Summary),
    Unresolved { quarters: u32 },
}

impl ResultKind {
    pub fn complete(self) -> Test<Summary> {
        match self {
            Self::Complete(summary) => Ok(summary),
            Self::Unresolved { .. } => Err("incomplete support".into()),
        }
    }
}

fn summarize(run: &Run, risks: [f64; 2]) -> Summary {
    let [a, b] = risks;
    let [first, second] = run.quarters;
    let (p, q) = (f64::from(first) / 4.0, f64::from(second) / 4.0);
    let mean = p * a + q * b;
    let within = p * a * (1.0 - a) + q * b * (1.0 - b);
    let between = p * (a - mean).powi(2) + q * (b - mean).powi(2);
    let empirical = run
        .draws
        .iter()
        .map(|draw| if draw.first() { a } else { b })
        .sum::<f64>() /
        1024.0;
    Summary {
        risks,
        mean,
        within,
        between,
        empirical,
        mc_se: (between / 1024.0).sqrt(),
    }
}

/// Model one private all-or-nothing acceptance over the two authorized
/// branch journals. The first grant can lapse during the second branch.
fn fence(staged: &[Binding; 2], current: &[Option<Binding>; 2]) -> Test<()> {
    if !staged.iter().copied().map(Some).eq(current.iter().copied()) {
        return Err("unavailable".into());
    }
    Ok(())
}

pub fn evaluate(
    run: &Run,
    scenario: Scenario,
    challenge: Challenge,
) -> Test<ResultKind> {
    let [straight, crossed] = run.scenarios();
    let first = Binding::new(run, straight.0, scenario, Challenge::None)?;
    let second = Binding::new(run, crossed.0, scenario, challenge)?;
    let staged = [first, second];
    let mut current = [Some(first), Some(second)];
    let mut unresolved = 0;
    let mut risks = [0.0; 2];
    for ((binding, slot), (_, mass)) in
        staged.iter().zip(&mut risks).zip(run.scenarios())
    {
        let result = binding.evaluate()?;
        match result {
            Disposition::Distribution([_, risk])
                if binding.target == Target::required() =>
            {
                *slot = risk
            },
            _ => unresolved += mass,
        }
    }
    if challenge == Challenge::Revoke {
        current = [None, Some(second)];
    }
    fence(&staged, &current)?;
    if unresolved > 0 {
        return Ok(ResultKind::Unresolved {
            quarters: unresolved,
        });
    }
    Ok(ResultKind::Complete(summarize(run, risks)))
}

#[test]
fn no_reuse_if_only_the_root_changes() -> Test<()> {
    let [run, _] = crate::tape::read(crate::RAW)?;
    let bindings = [
        Binding::new(
            &run,
            Matching::Straight,
            Scenario::default(),
            Challenge::None,
        )?,
        Binding::new(
            &run,
            Matching::Crossed,
            Scenario::default(),
            Challenge::None,
        )?,
    ];
    let [a, b] = bindings;
    assert!(
        fence(&bindings, &[Some(Binding { x: 1002, ..a }), Some(b)]).is_err()
    );
    Ok(())
}
