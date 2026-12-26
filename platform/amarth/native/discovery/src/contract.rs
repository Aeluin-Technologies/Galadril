//! Application ports and private receipts.
use std::collections::BTreeMap;

use amarth_graph::{
    CandidateGraph, CheckedGraph, Edge, GraphError, Revision, Study, Variable,
    VariableId,
};

/// Design declarations from the immutable study manifest. None means unknown.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Premises {
    /// Acyclic at the study resolution.
    pub acyclic: Option<bool>,
    /// Causal Markov condition.
    pub markov: Option<bool>,
    /// Faithfulness for the admitted population.
    pub faithful: Option<bool>,
    /// Causal sufficiency including possible inaccessible causes.
    pub sufficient: Option<bool>,
    /// Eligible sampling units are independent.
    pub independent_units: Option<bool>,
    /// No selection conditioning.
    pub selection_free: Option<bool>,
    /// The pinned CI procedure is appropriate for these measurements.
    pub valid_ci: Option<bool>,
}

impl Premises {
    pub(crate) fn eligible(self) -> bool {
        [
            self.acyclic,
            self.markov,
            self.faithful,
            self.sufficient,
            self.independent_units,
            self.selection_free,
            self.valid_ci,
        ]
        .into_iter()
        .all(|p| p == Some(true))
    }
}

/// Run-specific ceilings, subordinate to implementation limits.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Budget {
    /// Distinct CI calls, including failures.
    pub tests: usize,
    /// Maximum conditioning cardinality.
    pub depth: usize,
    /// Search checkpoints including cached lookups and rule scans.
    pub steps: usize,
}

/// The host resolves all handles before use and authorizes private staging
/// separately.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Request {
    /// Admitted study and projection.
    pub study: Study,
    /// Exact method, design, split, sample, mask, evidence, and test
    /// settings.
    pub protocol: Revision,
    /// Reserved candidate generation.
    pub output: Revision,
    /// Complete authorized feature universe including isolates.
    pub variables: Vec<Variable>,
    /// Explicit method requirements.
    pub premises: Premises,
    /// Work allocation for this invocation.
    pub budget: Budget,
}

/// Canonical symmetric CI request in the admitted study.
#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub struct Query {
    /// Lower endpoint.
    pub left: VariableId,
    /// Higher endpoint.
    pub right: VariableId,
    /// Strictly ordered conditioning set excluding both endpoints.
    pub given: Vec<VariableId>,
}

/// Binary decision under the pinned protocol. Neither variant is an effect.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Decision {
    /// Remove from the skeleton.
    Independent,
    /// Keep unless another test supplies a separator.
    Dependent,
}

/// Accounting at a search checkpoint.
#[derive(Default, Clone, Copy, Debug, Eq, PartialEq)]
pub struct Cost {
    /// Distinct tests dispatched.
    pub attempted: usize,
    /// Reused exact queries within this admitted invocation.
    pub reused: usize,
    /// Deepest dispatched test, absent before the first call.
    pub deepest: Option<usize>,
    /// Search checkpoints consumed.
    pub steps: usize,
}

/// Live admission or adapter failure. No failure implies independence.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Stop {
    /// Admission lost or wrong evidence binding.
    Denied,
    /// Job cancellation.
    Cancelled,
    /// Test has insufficient evidence.
    Unavailable,
    /// Invalid or incomplete response.
    InvalidResponse,
    /// Worker failure.
    Failed,
}

/// A bounded, study-specific CI session. Implementations must reject
/// mismatched protocols and enforce deadlines and cancellation inside blocking
/// operations.
pub trait Evidence {
    /// Check the entire request against live authority and current
    /// cancellation.
    ///
    /// # Errors
    /// Return a stop reason before accessing unavailable evidence.
    fn check(&self, request: &Request) -> Result<(), Stop>;
    /// Evaluate one symmetric query with the pinned sample and mask.
    /// # Errors
    /// Refuse failed, unavailable and malformed tests explicitly.
    fn test(&mut self, query: &Query) -> Result<Decision, Stop>;
}

/// Terminal dispositions without a candidate.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    /// Malformed scope, duplicate variable, or unsupported design.
    Incompatible,
    /// No pair can be tested.
    NoPairs,
    /// A required subset, dispatch, or rule scan exceeded a bound.
    Incomplete(Cost),
    /// Incompatible orientations or cycle.
    Conflict,
    /// Private result discarded before handoff.
    Stopped(Stop),
    /// A single test failed. Includes the attempted call.
    Test(Stop, Cost),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for Error {}

/// Unshielded triple in endpoint, center, endpoint order.
pub type Triple = (VariableId, VariableId, VariableId);

/// Conservative decision over all retained and final-neighborhood separators.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Classification {
    /// All omit the middle.
    Collider,
    /// All include the middle.
    NonCollider,
    /// Disagreement or missing support.
    Ambiguous,
}

/// Justification for a direction. Other coordinates follow from the oriented
/// pair.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub enum Rule {
    /// Unanimous collider with this other parent.
    Collider(VariableId),
    /// Avoid a forbidden collider with this parent.
    R1(VariableId),
    /// Avoid a cycle through this intermediate.
    R2(VariableId),
    /// Two nonadjacent parents of the target.
    R3(VariableId, VariableId),
}

/// One successful implication, in synchronous batch order.
#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub struct Witness {
    /// Source.
    pub from: VariableId,
    /// Target.
    pub to: VariableId,
    /// Triggering premise.
    pub rule: Rule,
}

/// Private, complete search receipt. Partial orientations remain unchecked.
/// This cannot attest class validity, identification or permission to release.
#[derive(Debug, Clone, Eq, PartialEq)]
pub struct Discovery {
    pub(crate) graph: CandidateGraph,
    pub(crate) tests: BTreeMap<Query, Decision>,
    pub(crate) triples: BTreeMap<Triple, Classification>,
    pub(crate) witnesses: Vec<Witness>,
    pub(crate) cost: Cost,
    pub(crate) protocol: Revision,
    pub(crate) premises: Premises,
    pub(crate) budget: Budget,
}

impl Discovery {
    /// Admitted study including its exact projection.
    pub fn study(&self) -> Study {
        self.graph.study()
    }

    /// Reserved output generation.
    pub fn revision(&self) -> Revision {
        self.graph.revision()
    }

    /// All input coordinates, including isolates.
    pub fn variables(&self) -> &[Variable] {
        self.graph.variables()
    }

    /// Proposed marks. A tail pair may still reflect ambiguous triple
    /// evidence.
    pub fn edges(&self) -> &[Edge] {
        self.graph.edges()
    }

    /// Check the entire candidate class within the graph validation budget.
    /// Ambiguous triple evidence leaves the result partial, even when the
    /// marks alone coincide with a canonical class. No release authority
    /// follows.
    ///
    /// # Errors
    /// Propagates structural failures and exhaustion of the independent class
    /// check.
    pub fn checked_class(&self) -> Result<Option<CheckedGraph>, GraphError> {
        if self
            .triples
            .values()
            .any(|c| *c == Classification::Ambiguous)
        {
            return Ok(None);
        }
        self.graph.clone().validate().map(Some)
    }

    /// Full tested family. Independent entries are the separator receipts.
    pub fn tests(&self) -> &BTreeMap<Query, Decision> {
        &self.tests
    }

    /// Conservative classifications.
    pub fn triples(&self) -> &BTreeMap<Triple, Classification> {
        &self.triples
    }

    /// Ordered rule applications.
    pub fn witnesses(&self) -> &[Witness] {
        &self.witnesses
    }

    /// Search accounting.
    pub fn cost(&self) -> Cost {
        self.cost
    }

    /// Frozen protocol including CI settings.
    pub fn protocol(&self) -> Revision {
        self.protocol
    }

    /// Declared premises.
    pub fn premises(&self) -> Premises {
        self.premises
    }

    /// Requested ceilings.
    pub fn budget(&self) -> Budget {
        self.budget
    }
}

/// Native discovery algorithm or isolated adapter behind a shared study
/// boundary.
pub trait Discover<Session: ?Sized> {
    /// Method-specific private candidate and receipts.
    type Candidate;
    /// Stage a private candidate from the admitted evidence only.
    /// # Errors
    /// Refuse invalid designs, interrupted work or conflicting evidence.
    fn discover(
        &self,
        request: &Request,
        evidence: &mut Session,
    ) -> Result<Self::Candidate, Error>;
}
