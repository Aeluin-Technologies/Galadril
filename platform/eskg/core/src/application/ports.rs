use crate::Ref;
/// Poll before each bounded unit and before handing off staged outputs.
pub trait Cancellation {
    /// True once the caller has withdrawn the request.
    fn cancelled(&self) -> bool;
}

/// Dependency semantics for change propagation.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum InfluenceKind {
    /// Grounded premise.
    Logical,
    /// Factor or solver input.
    Probabilistic,
    /// Identification or causal model input.
    Causal,
    /// Ranking or graph contributor.
    Associative,
    /// Production ancestry.
    Provenance,
    /// Execution prerequisite.
    Execution,
}

/// Directed dependency from an input to a consumer. Only logical groups are alternatives.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Influence {
    /// Exact contributor.
    pub input: Ref,
    /// Result affected by changes.
    pub consumer: Ref,
    /// Dependency semantics.
    pub kind: InfluenceKind,
    /// Typed operation site.
    pub site: u32,
    /// Justification or contributor set.
    pub group: u32,
    /// Position within this group.
    pub occurrence: u32,
}
