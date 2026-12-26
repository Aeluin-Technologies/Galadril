//! Competing, falsifiable explanations, never newly inferred graph vertices.

use amarth_graph::Revision;

use crate::{Comparison, Gain, Status};

/// Allowed observational discriminators in the standalone profile.
#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub enum Measurement {
    /// Compare readings with a calibrated independent standard.
    IndependentInstrument,
    /// Reconstruct inclusion rates against an external sampling frame.
    SamplingFrame,
    /// Repeat prediction on a fresh block with a measured baseline covariate.
    BaselineStrata,
    /// Refit a nonlinear measured-only comparator and check a future block.
    FutureBlock,
}

/// Nonexclusive rivals for a rejected fitted null.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Explanation {
    /// Differential measurement can shift residuals with unchanged structural
    /// law.
    SensorDrift,
    /// Composition alone can change the error distribution.
    SelectionChange,
    /// A missing predictor may explain systematic residual variation.
    OmittedPredictor,
    /// A measured-only nonlinear model may suffice.
    FunctionalForm,
}

/// A rival and one prospective check conditional on its premise.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Alternative {
    /// Mechanism under consideration, without a probability or entity claim.
    pub explanation: Explanation,
    /// Assumption needed for this particular check.
    pub premise: &'static str,
    /// Evidence that would challenge this restricted explanation.
    pub refuter: &'static str,
    /// Prospective discriminator, subject to independent admission.
    pub test: Measurement,
}

const RIVALS: [Alternative; 4] = [
    Alternative {
        explanation: Explanation::SensorDrift,
        premise: "The standard is independent and stable across environments.",
        refuter: "No offset or gain change within prespecified equivalence margins.",
        test: Measurement::IndependentInstrument,
    },
    Alternative {
        explanation: Explanation::SelectionChange,
        premise: "The frame covers all eligible strata and inclusion depends only on these strata.",
        refuter: "The discrepancy persists after restoring identical stratum weights.",
        test: Measurement::SamplingFrame,
    },
    Alternative {
        explanation: Explanation::OmittedPredictor,
        premise: "The proposed baseline proxy is reliable with overlap and precedes the outcome.",
        refuter: "Its prespecified incremental predictive gain is excluded on fresh units.",
        test: Measurement::BaselineStrata,
    },
    Alternative {
        explanation: Explanation::FunctionalForm,
        premise: "The frozen nonlinear comparator covers the proposed response shape.",
        refuter: "The same discrepancy recurs under this comparator in an independent block.",
        test: Measurement::FutureBlock,
    },
];

/// Request for a separately admitted successor study. Never mutates the graph.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Review {
    /// No rejection. Neither validation nor equivalence follows.
    Abstain(Status),
    /// Reopen the target mechanism and retain structural alternatives.
    Reconsider {
        /// Immutable challenged revision.
        predecessor: Revision,
        /// Prefer a direct check on observed predictive gain, then cost and
        /// canonical order.
        measurement: Option<Measurement>,
    },
}

pub(super) fn review(
    graph: Revision,
    results: impl Iterator<Item = Comparison>,
    allowed: &[(Measurement, u32)],
    gains: &[Gain],
) -> (Review, &'static [Alternative]) {
    let predictive_gain = gains.iter().any(|g| g.supports_review());
    let mut status = if predictive_gain {
        Status::Discrepancy
    } else if gains.iter().any(|g| !g.improvement.can_reject) {
        Status::Underpowered
    } else {
        Status::Unresolved
    };
    for result in results {
        if result.status == Status::Discrepancy {
            status = Status::Discrepancy;
            break;
        }
        if status == Status::Unresolved &&
            result.status == Status::Underpowered
        {
            status = Status::Underpowered;
        }
    }
    if status != Status::Discrepancy {
        return (Review::Abstain(status), &[]);
    }
    let measurement = allowed
        .iter()
        .min_by_key(|(test, cost)| {
            (
                predictive_gain && *test != Measurement::BaselineStrata,
                *cost,
                *test,
            )
        })
        .map(|(test, _)| *test);
    (
        Review::Reconsider {
            predecessor: graph,
            measurement,
        },
        &RIVALS,
    )
}
