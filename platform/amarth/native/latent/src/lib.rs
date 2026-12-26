//! Private diagnostics for already admitted measurements and declared
//! hypotheses.
//!
//! The host resolves all manifests, including the coherent identity draw,
//! before constructing inputs. It must replay after corrections and recheck
//! all premises at fenced release. No authorization, identity, intervention or
//! storage port.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod measurement;
pub use measurement::{Drift, FactorCheck, compare_calibration, diagnose};

#[cfg(test)]
mod tests;

/// Non-disclosing input failures.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    /// A probability or standardized moment is outside its domain.
    InvalidNumber,
    /// The correlation matrix has a negative principal minor beyond roundoff.
    InvalidMatrix,
    /// The specified design does not match the admitted graph.
    InvalidDesign,
    /// The likelihood of the observation vanishes under the specified model.
    NoSupport,
    /// Floating-point precision cannot safely preserve the required support.
    PrecisionLoss,
}

impl std::fmt::Display for Error {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "{self:?}")
    }
}
impl std::error::Error for Error {}

/// Equivalence remaining after fitting, as stated by the model's recovery
/// theorem.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Recovery {
    /// Arbitrary invertible changes of basis within a hidden block.
    Block,
    /// Permutations and componentwise invertible transformations remain.
    PermutationAndScale,
    /// An unanchored reflective factor has unknown sign.
    Sign,
    /// The study supplies independently calibrated coordinates.
    Calibrated,
}

/// Interpretability of a coordinate, independent of causal identification.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Coordinate {
    /// Equivalent representations need not agree on the named coordinate.
    Ambiguous,
    /// Physical interpretation depends on continued validity of the
    /// calibration.
    ConditionalOnCalibration,
}

impl Recovery {
    /// State what the declared recovery class alone allows.
    pub fn coordinate(self) -> Coordinate {
        match self {
            Self::Calibrated => Coordinate::ConditionalOnCalibration,
            Self::Block | Self::PermutationAndScale | Self::Sign => {
                Coordinate::Ambiguous
            },
        }
    }
}

#[cfg(test)]
mod hypothesis_tests;

mod hypothesis;
pub use hypothesis::{
    Alternative, Discriminator, Evidence, Explanation, Mechanism, Search,
    explain,
};

mod filter;
pub use filter::{BinaryStep, Reading, Update, filter};

#[cfg(test)]
mod regime_tests;

mod regime;
pub use regime::{Comparison, RegimePlan, Sample, Score, compare_regimes};

#[cfg(test)]
mod inclusion_tests;

mod frequencies;
mod inclusion;
pub use inclusion::{CellSupport, InclusionComparison, compare_inclusion};
