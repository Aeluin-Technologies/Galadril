use crate::{Extent, Key, Ref, RoleOccurrence};

/// Explicit reported sign. Withdrawal never creates an opposite.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Polarity {
    /// Affirms the proposition.
    Positive,
    /// Denies the proposition.
    Negative,
}

/// Epistemic status kept separate from polarity.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Mode {
    /// Direct acquisition.
    Observation,
    /// Attributed report.
    Statement,
    /// Revisable explanation.
    Hypothesis,
    /// Independently checked derivation.
    Deduction,
    /// Recorded choice.
    Decision,
}

/// Literal occurrence referencing canonical bytes held by the GOL owner.
/// Literals are never implicitly promoted to walk vertices.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Literal {
    /// Declared role key.
    pub role: Key,
    /// Occurrence index within the role.
    pub ordinal: u32,
    /// Exact type declaration.
    pub datatype: Ref,
    /// Handle to the original typed value.
    pub value: Key,
    /// Unit definition when present.
    pub unit: Option<Ref>,
}

/// Original argument with explicit addressing semantics.
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Term {
    /// Graph incidence.
    Address(RoleOccurrence),
    /// Typed value.
    Literal(Box<Literal>),
}
impl Term {
    /// Original role identifier and occurrence ordinal.
    pub fn position(&self) -> (&str, u32) {
        match self {
            Self::Address(role) => (role.role(), role.ordinal()),
            Self::Literal(v) => (v.role.as_str(), v.ordinal),
        }
    }
}

/// Untrusted proposal. Only the complete tuple can pass the owner boundary.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Claim {
    /// Immutable assertion or hypothesis revision.
    pub reference: Ref,
    /// Exact manifest handle binding the complete GraphGolReference,
    /// namespace, installation, deployment, archive digest, imports,
    /// approved profile, required capabilities and verification evidence.
    pub predicate: Ref,
    /// Occurrences in original argument order.
    pub terms: Vec<Term>,
    /// Explicit assertion or denial.
    pub polarity: Polarity,
    /// How this proposition is warranted.
    pub mode: Mode,
    /// Aligned phenomenon time.
    pub extent: Extent,
    /// Pinned assumption environment.
    pub environment: Ref,
    /// Other explanations, without automatic exclusion.
    pub competitors: Vec<Ref>,
    /// Ordered evidence or support manifests, retaining repeated mentions,
    /// attribution, transformations, root lineage and security obligations.
    pub sources: Vec<Ref>,
}

/// Owner response for exactly one original argument.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Binding {
    /// Exact target at the specified cut, absent for literals.
    pub resolved: Option<Ref>,
    /// Position of the role in the deployed definition.
    pub role_index: u32,
    /// Whether ordinal order contributes to equality.
    pub ordered: bool,
    /// Injective owner handle to the canonical typed term after equality
    /// rewriting, respecting exact versus stable addressing.
    pub canonical: Key,
}
