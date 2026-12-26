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

use crate::{Extent, Key};

/// Live projection metadata without private commit counters or payloads.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Record {
    /// Immutable head.
    pub reference: Ref,
    /// Aligned phenomenon time.
    pub extent: Extent,
}

/// Internal projection supplied by a trusted admission port. Never a release permit.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Snapshot {
    /// Private host binding to verified tenant, actor, purpose, partitions and obligations.
    pub scope: Key,
    /// Approved operation profile.
    pub profile: Key,
    /// Private recording cut.
    pub cut: u64,
    /// Projection-local frontier.
    pub frontier: u64,
    /// Authorized rows in line order.
    pub records: Vec<Record>,
    /// Exact membership pins, including empty selections.
    pub selectors: Vec<Ref>,
}

/// Visible before and after images. Absence indicates insertion or withdrawal.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Change {
    /// Prior admitted image.
    pub before: Option<Record>,
    /// Successor admitted image.
    pub after: Option<Record>,
}

/// Complete projection-local delta with private retry identity.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ChangeBatch {
    /// Opaque admitted scope.
    pub scope: Key,
    /// Prior frontier.
    pub expected: u64,
    /// Next frontier.
    pub successor: u64,
    /// Scoped idempotency key.
    pub key: Key,
    /// Atomic changes ordered by line.
    pub changes: Vec<Change>,
}
