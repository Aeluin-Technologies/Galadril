//! Private import of static causal-learn and pcalg endpoint matrices.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

#[cfg(test)]
mod tests;
mod validation;
use amarth_graph::{
    CheckedGraph, Edge, Family, Limits, Revision, Study, Variable, VariableId,
};
pub use validation::import;

/// Algorithm identities have distinct class semantics.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Method {
    /// Stable causal-learn PC, requiring sufficiency.
    Pc,
    /// causal-learn FCI.
    Fci,
    /// pcalg RFCI with local retesting.
    Rfci,
}

/// Sampling selection policy.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Selection {
    /// No conditioning on inclusion.
    Absent,
    /// All tests share one pinned inclusion event.
    Fixed(Revision),
    /// Unknown or nonuniform inclusion, refused.
    Unknown,
}

/// Host declarations. Unknown does not satisfy a required premise.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Premises {
    /// Markov generating law.
    pub markov: Option<bool>,
    /// Faithfulness.
    pub faithful: Option<bool>,
    /// Acyclic source.
    pub acyclic: Option<bool>,
    /// Independent sampling units.
    pub independent_units: Option<bool>,
    /// CI calibration under the admitted sample and mask.
    pub valid_ci: Option<bool>,
    /// Causal sufficiency for PC only.
    pub sufficient: Option<bool>,
}

/// Independently approved worker profile.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Profile {
    /// Input study and projection.
    pub study: Study,
    /// Immutable artifact, CI settings, mask, algorithm rules and run
    /// receipts.
    pub protocol: Revision,
    /// Reserved output key.
    pub output: Revision,
    /// Complete row and column manifest, including isolates.
    pub variables: Vec<Variable>,
    /// Requested learner.
    pub method: Method,
    /// Optional conditioning depth cap.
    pub depth: Option<u32>,
    /// Optional discriminating path cap.
    pub path: Option<u32>,
    /// Inclusion design.
    pub selection: Selection,
    /// Whether background restrictions were applied.
    pub background: bool,
    /// Method requirements.
    pub premises: Premises,
    /// Independent D1 validation limits.
    pub limits: Limits,
}

/// causal-learn annotations are preserved as worker codes only.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Directness {
    /// Worker dd property.
    Dd,
    /// Worker pd property.
    Pd,
}

/// Worker latent-property codes.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Latent {
    /// Worker nl property.
    Nl,
    /// Worker pl property.
    Pl,
}

/// Directed edge decorations from the parallel FCI edge list.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Colors {
    /// Directness property.
    pub directness: Directness,
    /// Latent property.
    pub latent: Latent,
}

/// Worker search disposition independent of the structural check.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Completion {
    /// Worker attests completion.
    Complete,
    /// A search limit prevented required work.
    Truncated,
    /// Conflicting orientations.
    Conflict,
    /// No usable CI evidence.
    NoEvidence,
    /// Worker failed or cancelled.
    Failed,
}

/// An ordered pair and one reported separating set. Repeated reports matter.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Separator {
    /// First endpoint.
    pub x: VariableId,
    /// Second endpoint.
    pub y: VariableId,
    /// Reported conditioning coordinates.
    pub given: Vec<VariableId>,
}

/// Bounded matrix envelope decoded by a separately authenticated host.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Frame<'a> {
    /// Echoed execution binding.
    pub profile: Profile,
    /// Worker version.
    pub version: &'a str,
    /// Worker entry point.
    pub entry: &'a str,
    /// Worker disposition.
    pub completion: Completion,
    /// Numeric rows as returned by the worker.
    pub matrix: Vec<Vec<i8>>,
    /// FCI companion edges with resolved marks and optional decorations.
    pub edge_list: Option<Vec<(Edge, Option<Colors>)>>,
    /// Ambiguous triples in endpoint, middle, endpoint order.
    pub ambiguous: Vec<(VariableId, VariableId, VariableId)>,
    /// Unavailable and genuinely empty separator logs stay distinct.
    pub separators: Option<Vec<Separator>>,
}

/// No unrestricted checked class can be returned.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Abstain {
    /// RFCI outputs need their own semantics.
    Rfci,
    /// Restricted background knowledge.
    Restricted,
    /// Truncated or explicitly capped external search.
    Incomplete,
    /// Conflicting worker orientation evidence.
    Conflict,
    /// Unresolved triples or competing separating sets.
    Ambiguous,
    /// D1 could not finish exhaustive reconstruction.
    Budget,
    /// D1 rejected the proposed whole class.
    NonCanonical,
}

/// Private structural import retaining the complete worker frame.
#[derive(Debug)]
pub struct Report<'a> {
    frame: &'a Frame<'a>,
    edges: Vec<Edge>,
    class: Result<CheckedGraph, Abstain>,
}
impl Report<'_> {
    /// Original matrix, method, declarations and evidence.
    pub fn frame(&self) -> &Frame<'_> {
        self.frame
    }

    /// Resolved worker marks even on explicit structural abstention.
    pub fn edges(&self) -> &[Edge] {
        &self.edges
    }

    /// Independent structural result, without authority or statistical
    /// validity.
    ///
    /// # Errors
    ///
    /// Gives the exact abstention disposition.
    pub fn checked(&self) -> Result<&CheckedGraph, Abstain> {
        self.class.as_ref().map_err(|why| *why)
    }
}

/// Rejected requests and malformed or unusable worker frames.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    /// Wrong learner, settings, scope or worker version.
    Binding,
    /// Unsupported design.
    Design,
    /// Missing test evidence.
    NoEvidence,
    /// Worker failure or cancellation.
    Worker,
    /// Excessive shape or receipts.
    Budget,
    /// Wrong dimensions, duplicate coordinates or invalid endpoint pair.
    Layout,
    /// Inconsistent companion edge or witness.
    Evidence,
}
impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for Error {}
