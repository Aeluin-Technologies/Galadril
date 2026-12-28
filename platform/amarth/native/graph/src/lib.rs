//! Bounded structural checks on a single admitted Amarth study.
//!
//! The host resolves opaque handles against immutable manifests before
//! constructing values and rechecks authorization at publication. Structural
//! validation conveys neither identification nor permission to inspect data.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

mod classes;
mod dynamic;
mod equilibrium;
mod graph;
mod rank;
mod relational;
mod separation;
#[cfg(test)]
mod tests;
mod vocabulary;

pub use dynamic::{DynamicScm, Transition};
pub use equilibrium::{Equation, LinearBlock, Residual};
pub use graph::{CandidateGraph, CheckedGraph, Limits, Receipt};
pub use relational::{
    Cardinality, Grounding, Member, RelationalRule, Relationship, Skeleton,
};
pub use vocabulary::{
    Domain, Edge, Family, Mark, Revision, Role, Scope, Study, Variable,
    VariableId,
};

/// Payload-free rejection categories for the standalone graph kernel.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum GraphError {
    /// A required handle is zero or a dimension is invalid.
    InvalidValue,
    /// Inputs belong to different admission cuts.
    ScopeMismatch,
    /// A declared vertex occurs twice.
    DuplicateVertex,
    /// A required vertex is absent.
    UnknownVertex,
    /// The pair has identical occurrence keys.
    SelfEdge,
    /// Duplicate or conflicting marks occur on a pair.
    Conflict,
    /// The family excludes these marks or roles.
    Incompatible,
    /// Directed edges form a cycle.
    Cycle,
    /// Lag and occurrence time disagree.
    Chronology,
    /// The structure does not represent a complete equivalence class.
    NotCanonical,
    /// Requested checks exceed a supported bound.
    Budget,
}

impl std::fmt::Display for GraphError {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "{self:?}")
    }
}
impl std::error::Error for GraphError {}
