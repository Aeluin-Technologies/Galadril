//! Exploratory terminal-state discrepancies for a supplied decision point.

use std::collections::BTreeSet;

use amarth_graph::{Study, VariableId};

use crate::Error;

/// Independent training-log support for a channel's observed final value.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct StateEvidence {
    /// Authorized alias in the decision-point study.
    pub variable: VariableId,
    /// Training logs where this value occurs or falls in the numeric range.
    pub covered: u32,
    /// Training logs in which this channel is observed.
    pub observed: u32,
    /// Most recent update through the inclusive decision point in study
    /// ticks.
    pub last_change: u64,
}

/// Rank final states supported by at most 10% of at least ten ordinary logs.
///
/// Smaller support wins. Ties favor earlier publication, then alias order.
/// Empty output means abstention. This comparison makes no exchangeability
/// claim between ordinary and faulty recordings. It cannot identify causes.
///
/// # Errors
/// Rejects invalid counts, more than 4096 channels, repeated or foreign
/// aliases.
pub fn rank_states(
    study: Study,
    rows: &[StateEvidence],
) -> Result<Vec<VariableId>, Error> {
    if rows.len() > 4096 {
        return Err(Error::Budget);
    }
    let mut seen = BTreeSet::new();
    let mut candidates = Vec::new();
    for row in rows {
        if row.variable.study() != study {
            return Err(Error::Binding);
        }
        if !seen.insert(row.variable) {
            return Err(Error::Duplicate);
        }
        if row.covered > row.observed {
            return Err(Error::InvalidValue);
        }
        if row.observed >= 10 && row.covered <= row.observed / 10 {
            candidates.push(row);
        }
    }
    candidates.sort_unstable_by(|a, b| {
        let lhs = u64::from(a.covered) * u64::from(b.observed);
        let rhs = u64::from(b.covered) * u64::from(a.observed);
        lhs.cmp(&rhs)
            .then(a.last_change.cmp(&b.last_change))
            .then(a.variable.cmp(&b.variable))
    });
    Ok(candidates.into_iter().map(|row| row.variable).collect())
}
