//! One-variable predictive comparisons under a common frozen training design.

use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{Revision, VariableId};

use crate::diagnostics::gain_signs;
use crate::{Error, SignTest};

/// Evidence for reviewing an observed predictor under a new study revision.
/// An association can reflect selection or measurement error. No arrow
/// follows.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Gain {
    /// Fit without the added predictor.
    pub restricted: Revision,
    /// Fit with exactly one additional measured predictor.
    pub expanded: Revision,
    /// Existing measured variable to re-examine.
    pub addition: VariableId,
    /// Sign test on the decrease in absolute loss summed across environments.
    pub improvement: SignTest,
}

impl Gain {
    /// A positive imbalance after correcting the whole prespecified family.
    pub fn supports_review(self) -> bool {
        self.improvement.positive > self.improvement.negative &&
            self.improvement.adjusted_p <= 0.05
    }
}

pub(super) fn contrasts(
    predictors: &BTreeMap<Revision, BTreeSet<VariableId>>,
    losses: &BTreeMap<Revision, Vec<f64>>,
    count: u32,
    live: &mut impl FnMut() -> bool,
) -> Result<Vec<Gain>, Error> {
    let mut gains = Vec::new();
    for (&restricted, base) in predictors {
        if !live() {
            return Err(Error::Cancelled);
        }
        for (&expanded, rival) in predictors {
            if base.len() + 1 != rival.len() || !base.is_subset(rival) {
                continue;
            }
            let addition = rival
                .difference(base)
                .next()
                .copied()
                .ok_or(Error::Design)?;
            let before = losses.get(&restricted).ok_or(Error::Binding)?;
            let after = losses.get(&expanded).ok_or(Error::Binding)?;
            let improvement = gain_signs(
                before.iter().zip(after).map(|(a, b)| a - b),
                count,
            );
            gains.push(Gain {
                restricted,
                expanded,
                addition,
                improvement,
            });
        }
    }
    Ok(gains)
}
