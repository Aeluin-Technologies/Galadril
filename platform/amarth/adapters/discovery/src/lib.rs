//! Private Tigramite PCMCI+ tensor import. No projection into a static DAG.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[cfg(test)]
mod tests;

mod validation;
use amarth_graph::{Revision, Role, Study, Variable, VariableId};
pub use validation::import;

/// Required premises for a regular, sufficient time-series model.
/// Unknown premises fail admission independently of the observed tensor.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub struct Assumptions {
    /// Uniform cadence with adequate resolution.
    pub regular_sampling: Option<bool>,
    /// Causally stationary regime.
    pub stationary: Option<bool>,
    /// Causal sufficiency.
    pub sufficient: Option<bool>,
    /// Faithfulness.
    pub faithful: Option<bool>,
    /// Causal Markov property.
    pub markov: Option<bool>,
    /// No directed within-slice cycles.
    pub within_tick_acyclic: Option<bool>,
    /// Chosen horizon covers relevant history.
    pub adequate_history: Option<bool>,
    /// Serial CI and analytic partial correlation are appropriate.
    pub valid_serial_ci: Option<bool>,
    /// Absence of selection conditioning.
    pub selection_free: Option<bool>,
}

/// The pinned worker excludes contemporaneous cells from BH.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Correction {
    /// Uncorrected p matrix.
    None,
    /// Benjamini-Hochberg applied only to positive lags.
    LaggedBh,
}

/// Interim marks cannot leak into a completed matrix.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Stage {
    /// Skeleton before collider processing. Only uncorrected runs qualify.
    Skeleton,
    /// Returned PCMCI+ graph.
    Final,
}

/// Host-pinned inputs. The host resolves the protocol and independently
/// authenticates the worker result before invoking this private decoder.
#[derive(Debug, Clone, Eq, PartialEq)]
pub struct Profile {
    /// Study and admitted input cut.
    pub study: Study,
    /// Immutable worker artifact, run settings, sample, mask, limits and
    /// receipts.
    pub protocol: Revision,
    /// Ordered observed coordinates before temporal expansion.
    pub variables: Vec<Variable>,
    /// Inclusive positive lag horizon, with zero always present.
    pub max_lag: u16,
    /// Multiplicity policy.
    pub correction: Correction,
    /// Worker phase.
    pub stage: Stage,
    /// Explicit design declarations.
    pub assumptions: Assumptions,
}

/// One tagged tensor entry. Coordinates are attached at extraction before
/// transport.
#[derive(Debug, Clone)]
pub struct RawCell<'a> {
    /// Resolved source at negative lag or zero.
    pub source: VariableId,
    /// Resolved target at zero.
    pub target: VariableId,
    /// Exact graph string.
    pub mark: &'a str,
    /// Stored significance matrix value, including any correction.
    pub p_matrix: f64,
    /// Signed partial correlation.
    pub val_matrix: f64,
    /// Ordered worker sepset, including empty entries.
    pub separator: Vec<VariableId>,
}

/// First occurrence, middle at zero, final occurrence at zero.
pub type Triple = (VariableId, VariableId, VariableId);

/// Worker envelope for analytic ParCorr with no confidence matrix.
/// Inputs are borrowed. Wire readers must limit allocation before decoding.
#[derive(Debug, Clone)]
pub struct Frame<'a> {
    /// Worker-echoed binding.
    pub profile: Profile,
    /// Exact worker entry point.
    pub method: &'a str,
    /// Locked Tigramite version.
    pub version: &'a str,
    /// Literal worker correction argument.
    pub fdr_method: &'a str,
    /// Dimension names in transport order.
    pub axes: [&'a str; 3],
    /// Source-major full cube with lag varying fastest.
    pub cells: Vec<RawCell<'a>>,
    /// Ordered ambiguous triples, preserving both temporal and static
    /// occurrences.
    pub ambiguous_triples: Vec<Triple>,
}

/// Worker codes, distinct from validated D1 edge marks.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Code {
    /// No adjacency returned.
    Absent,
    /// Forward arrow.
    Forward,
    /// Mirror of a contemporaneous arrow.
    Reverse,
    /// Unoriented within-slice pair.
    Unoriented,
    /// Conflicting orientation proposals.
    Conflict,
    /// Optional adjacency in the skeleton.
    Interim,
    /// Optional forward direction in the skeleton.
    InterimForward,
    /// Optional reverse direction in the skeleton.
    InterimReverse,
}

impl Code {
    /// Round-trip the exact Tigramite token.
    pub fn code(self) -> &'static str {
        match self {
            Self::Absent => "",
            Self::Forward => "-->",
            Self::Reverse => "<--",
            Self::Unoriented => "o-o",
            Self::Conflict => "x-x",
            Self::Interim => "o?o",
            Self::InterimForward => "-?>",
            Self::InterimReverse => "<?-",
        }
    }
}

/// Matrix semantics only. An entry does not establish that a test ran.
/// Contemporaneous values concern adjacency, never direction probability.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Significance {
    /// Conventional untested diagonal 1.0 at zero lag.
    DiagonalPlaceholder,
    /// Unadjusted matrix entry.
    RawP(f64),
    /// BH-adjusted matrix entry, without a recoverable raw value.
    AdjustedQ(f64),
}

/// One preserved worker cell.
#[derive(Debug, Clone, PartialEq)]
pub struct Cell {
    /// Pinned source occurrence.
    pub source: VariableId,
    /// Pinned target occurrence.
    pub target: VariableId,
    /// Worker mark.
    pub mark: Code,
    /// Tagged matrix value.
    pub significance: Significance,
    /// Signed statistic even for absent links.
    pub statistic: f64,
    /// Original sepset, without causal interpretation.
    pub separator: Vec<VariableId>,
}

/// Lossless bounded import with no structural or identification claim.
#[derive(Debug, Clone, PartialEq)]
pub struct Tensor {
    profile: Profile,
    cells: Vec<Cell>,
    triples: Vec<Triple>,
}
impl Tensor {
    /// Frozen invocation.
    pub fn profile(&self) -> &Profile {
        &self.profile
    }

    /// Full ordered tensor, including diagonal and mirror entries.
    pub fn cells(&self) -> &[Cell] {
        &self.cells
    }

    /// Preserved ambiguous triples.
    pub fn ambiguous_triples(&self) -> &[Triple] {
        &self.triples
    }
}

/// Payload-free refusal. No partial tensor escapes on failure.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Error {
    /// Mismatched worker, study, projection, phase or correction.
    Binding,
    /// Unsupported assumptions, duplicate variables or invalid role.
    Design,
    /// Unsupported dimensions or excessive receipt size.
    Budget,
    /// Missing, aliased or reordered cell.
    Layout,
    /// Unknown or stage-incompatible code.
    Mark,
    /// Invalid or nonfinite statistic.
    Numeric,
    /// Inconsistent contemporaneous mirror or diagonal.
    Mirror,
    /// Directed contemporaneous cycle.
    Cycle,
    /// Invalid separator or ambiguous triple.
    Witness,
}
impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for Error {}
