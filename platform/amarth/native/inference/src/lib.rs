//! Finite inference over admitted Amarth studies. Outputs remain private until
//! a host checks transitive obligations and orders release with revocations.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod bounds;
mod conditional;
mod estimate;
mod identify;
#[cfg(test)]
mod interval_tests;
mod orders;
mod randomized;
mod replay;
#[cfg(test)]
mod tests;

use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CheckedGraph, Domain, Family, Revision, Role, VariableId};
pub use bounds::bounds;
pub use conditional::{
    ConditionalFunctional, ConditionalObstruction, ConditionalProof,
    ConditionalQuery, ConditionalVerified, identify_conditional,
    verify_conditional,
};
pub use estimate::Sample;
pub use estimate::intervals::{
    ArmRisk, Confidence, IndependentTarget, Standardized, standardize,
    standardize_while,
};
pub use identify::identify;
pub use orders::{FixingOrder, import_orders};
pub use randomized::{Assignment, Contrast, Stratum, randomized};
pub use replay::{Obstruction, verify};

type Set = BTreeSet<VariableId>;

/// One marginal intervention distribution under the positive finite profile.
/// The host must authenticate every pin and bind the complete population,
/// versions, law, sampling design, measurement and support assumptions.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Query<'g> {
    /// Admitted static graph with all variables observed.
    pub graph: &'g CheckedGraph,
    /// Full observational joint law and its sample manifest.
    pub law: Revision,
    /// Explicit consistency, modularity, no selection and positivity.
    /// Requires independent noises for DAGs or the unrestricted
    /// semi-Markovian model for ADMGs, without extra laws or restrictions.
    pub premises: Revision,
    /// Controlled variables and zero-based levels.
    pub interventions: BTreeMap<VariableId, u32>,
    /// Retained axes in ascending variable order.
    pub outcomes: BTreeSet<VariableId>,
}

/// Private scientific refusal categories. No numerical fallback.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    /// Malformed question, scope or sample shape.
    Invalid,
    /// No theorem for these roles, domains or family.
    Unsupported,
    /// Finite work or memory ceiling exceeded.
    Incomplete,
    /// Search evidence failed independent replay.
    InvalidProof,
    /// Sample lacks strict support.
    NoSupport,
    /// Arithmetic or normalization failed.
    Numerical,
    /// The caller stopped work before private staging.
    Interrupted,
}
impl std::fmt::Display for Error {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "{self:?}")
    }
}
impl std::error::Error for Error {}

fn levels(domain: Domain) -> Result<u32, Error> {
    match domain {
        Domain::Binary => Ok(2),
        Domain::Finite(k) | Domain::Ordered(k) if k >= 2 => Ok(k),
        _ => Err(Error::Unsupported),
    }
}

impl Query<'_> {
    fn validate(&self) -> Result<Set, Error> {
        let graph = self.graph;
        if !matches!(graph.family(), Family::Dag | Family::Admg) {
            return Err(Error::Unsupported);
        }
        if graph.variables().len() > 16 {
            return Err(Error::Incomplete);
        }
        let scope = graph.study().scope();
        if self.law.scope() != scope ||
            self.premises.scope() != scope ||
            self.interventions.is_empty() ||
            self.outcomes.is_empty() ||
            self.interventions.len() + self.outcomes.len() >
                graph.variables().len()
        {
            return Err(Error::Invalid);
        }
        let mut vertices = Set::new();
        for v in graph.variables() {
            if v.role() != Role::Observed || v.id().tick().is_some() {
                return Err(Error::Unsupported);
            }
            let k = levels(v.domain())?;
            if self.interventions.get(&v.id()).is_some_and(|&x| x >= k) {
                return Err(Error::Invalid);
            }
            vertices.insert(v.id());
        }
        if !self.outcomes.is_subset(&vertices) ||
            self.interventions
                .keys()
                .any(|a| !vertices.contains(a) || self.outcomes.contains(a))
        {
            return Err(Error::Invalid);
        }
        Ok(vertices)
    }
}

/// A fixing divides out the conditional of node given the remaining
/// nondescendants and all previously fixed coordinates.
#[derive(Clone, Debug, Eq, PartialEq)]
struct Fix {
    node: VariableId,
    given: Set,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct Block {
    district: Set,
    steps: Vec<Fix>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
enum Expression {
    Dag(BTreeMap<VariableId, Set>),
    Product {
        ancestors: Set,
        blocks: Vec<Block>,
    },
    Stuck {
        ancestors: Set,
        block: Block,
        residual: Set,
    },
}

/// Private derivation. Replay against the independently supplied question
/// before use. An obstruction cannot enter the estimator.
#[derive(Debug, Eq, PartialEq)]
pub struct Proof<'g> {
    query: Query<'g>,
    expression: Expression,
}

/// Verified marginal intervention distribution or witnessed nonidentification.
pub enum Verified<'p, 'g> {
    /// Admits evaluation on a supported joint sample.
    Functional(Functional<'p, 'g>),
    /// Intrinsic reachability failed for a required district.
    Obstruction(Obstruction<'p, 'g>),
}

/// Validated expression and its exact query.
pub struct Functional<'p, 'g>(&'p Proof<'g>);

impl Functional<'_, '_> {
    /// Exact verified target and immutable inputs.
    pub fn query(&self) -> &Query<'_> {
        &self.0.query
    }
}
