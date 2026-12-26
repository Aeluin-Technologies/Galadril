//! Scoped graph vocabulary.

use crate::GraphError;

/// Issuer coordinates. The trusted host must intern owner system and
/// installation injectively within each tenant. Workspace and collection are
/// separate handles.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Scope(u64, u64, u64, u64);
impl Scope {
    /// Bind an issuer namespace.
    ///
    /// # Errors
    ///
    /// Rejects missing (zero) coordinates.
    pub fn new(
        tenant: u64,
        issuer: u64,
        workspace: u64,
        collection: u64,
    ) -> Result<Self, GraphError> {
        if [tenant, issuer, workspace, collection].contains(&0) {
            return Err(GraphError::InvalidValue);
        }
        Ok(Self(tenant, issuer, workspace, collection))
    }

    /// Return tenant, issuer, workspace and collection in order.
    pub fn coordinates(self) -> (u64, u64, u64, u64) {
        (self.0, self.1, self.2, self.3)
    }
}

/// Immutable object occurrence in an issuer's kind-qualified handle table.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Revision(Scope, u64, u64);
impl Revision {
    /// Pin an object and its immutable generation.
    ///
    /// # Errors
    ///
    /// Rejects missing keys or generations.
    pub fn new(
        scope: Scope,
        key: u64,
        revision: u64,
    ) -> Result<Self, GraphError> {
        if key == 0 || revision == 0 {
            return Err(GraphError::InvalidValue);
        }
        Ok(Self(scope, key, revision))
    }

    /// Issuer namespace.
    pub fn scope(self) -> Scope {
        self.0
    }

    /// Stable key.
    pub fn key(self) -> u64 {
        self.1
    }

    /// Revision number.
    pub fn generation(self) -> u64 {
        self.2
    }
}

/// Joint study and admitted projection pin.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Study(Revision, Revision);
impl Study {
    /// Bind a study to its authorized projection.
    ///
    /// # Errors
    ///
    /// Rejects mixed namespaces.
    pub fn new(
        study: Revision,
        projection: Revision,
    ) -> Result<Self, GraphError> {
        if study.scope() != projection.scope() {
            return Err(GraphError::ScopeMismatch);
        }
        Ok(Self(study, projection))
    }

    /// Admitted namespace.
    pub fn scope(self) -> Scope {
        self.0.scope()
    }

    /// Immutable study.
    pub fn revision(self) -> Revision {
        self.0
    }

    /// Input projection cut.
    pub fn projection(self) -> Revision {
        self.1
    }
}

/// A variable key resolves definition, unit, scale and perspective in the
/// study manifest.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct VariableId(Study, u64, Option<i64>);
impl VariableId {
    /// Resolve a static coordinate.
    ///
    /// # Errors
    ///
    /// Rejects zero handles.
    pub fn new(study: Study, key: u64) -> Result<Self, GraphError> {
        if key == 0 {
            return Err(GraphError::InvalidValue);
        }
        Ok(Self(study, key, None))
    }

    /// Select a distinct occurrence on the study clock.
    pub fn at(self, tick: i64) -> Self {
        Self(self.0, self.1, Some(tick))
    }

    /// Study and cut.
    pub fn study(self) -> Study {
        self.0
    }

    /// Manifest handle.
    pub fn key(self) -> u64 {
        self.1
    }

    /// Optional occurrence tick.
    pub fn tick(self) -> Option<i64> {
        self.2
    }
}

/// Measurement space. Missingness is a separate mask.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Domain {
    /// Two levels.
    Binary,
    /// Nominal cardinality.
    Finite(u32),
    /// Ordinal cardinality.
    Ordered(u32),
    /// Nonnegative integer.
    Count,
    /// Scalar real.
    Real,
    /// Real vector with specified width.
    Vector(u32),
}

/// Structural role independent of a contrast.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Role {
    /// Observed substantive outcome or input.
    Observed,
    /// Unobserved substantive state.
    Hidden,
    /// Inclusion indicator.
    Selection,
    /// Availability indicator.
    Mask,
    /// Measured surrogate.
    Proxy,
    /// Environment.
    Context,
    /// Exogenous disturbance.
    Noise,
}

/// Typed variable at one occurrence.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Variable(VariableId, Domain, Role);
impl Variable {
    /// Declare a coordinate in the graph.
    ///
    /// # Errors
    ///
    /// Rejects empty domains and nonbinary indicators.
    pub fn new(
        id: VariableId,
        domain: Domain,
        role: Role,
    ) -> Result<Self, GraphError> {
        if matches!(
            domain,
            Domain::Finite(0) | Domain::Ordered(0) | Domain::Vector(0)
        ) || (matches!(role, Role::Selection | Role::Mask) &&
            domain != Domain::Binary)
        {
            return Err(GraphError::InvalidValue);
        }
        Ok(Self(id, domain, role))
    }

    /// Occurrence key.
    pub fn id(self) -> VariableId {
        self.0
    }

    /// Measurement space.
    pub fn domain(self) -> Domain {
        self.1
    }

    /// Structural role.
    pub fn role(self) -> Role {
        self.2
    }
}

/// Structural semantics required by the caller.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Family {
    /// Directed acyclic graph.
    Dag,
    /// Acyclic directed mixed graph for identification.
    Admg,
    /// Maximal ancestral graph.
    Mag,
    /// Completed partially directed acyclic graph.
    Cpdag,
    /// Partial ancestral graph.
    Pag,
}

/// Endpoint mark attached to one resolved coordinate.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Mark {
    /// Tail.
    Tail,
    /// Arrowhead.
    Head,
    /// Variable mark within an ancestral equivalence class.
    Circle,
}

/// Canonical marked pair with a revision pin for evidence and assumptions.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Edge(VariableId, VariableId, Mark, Mark, Revision);
impl Edge {
    /// Sort endpoints together with their marks.
    ///
    /// # Errors
    ///
    /// Rejects self-pairs, other cuts and foreign premises.
    pub fn new(
        a: VariableId,
        at_a: Mark,
        b: VariableId,
        at_b: Mark,
        premise: Revision,
    ) -> Result<Self, GraphError> {
        if a.study() != b.study() || premise.scope() != a.study().scope() {
            return Err(GraphError::ScopeMismatch);
        }
        match a.cmp(&b) {
            std::cmp::Ordering::Less => Ok(Self(a, b, at_a, at_b, premise)),
            std::cmp::Ordering::Greater => Ok(Self(b, a, at_b, at_a, premise)),
            std::cmp::Ordering::Equal => Err(GraphError::SelfEdge),
        }
    }

    /// Create a parent to child arrow.
    ///
    /// # Errors
    ///
    /// See [Self::new].
    pub fn directed(
        parent: VariableId,
        child: VariableId,
        premise: Revision,
    ) -> Result<Self, GraphError> {
        Self::new(parent, Mark::Tail, child, Mark::Head, premise)
    }

    /// Create a bidirected link.
    ///
    /// # Errors
    ///
    /// See [Self::new].
    pub fn bidirected(
        a: VariableId,
        b: VariableId,
        premise: Revision,
    ) -> Result<Self, GraphError> {
        Self::new(a, Mark::Head, b, Mark::Head, premise)
    }

    /// Lesser key.
    pub fn left(self) -> VariableId {
        self.0
    }

    /// Greater key.
    pub fn right(self) -> VariableId {
        self.1
    }

    /// Mark at lesser key.
    pub fn at_left(self) -> Mark {
        self.2
    }

    /// Mark at greater key.
    pub fn at_right(self) -> Mark {
        self.3
    }

    /// Evidence and assumption manifest.
    pub fn premise(self) -> Revision {
        self.4
    }

    /// Ordered parent and child only for an unambiguous arrow.
    pub fn direction(self) -> Option<(VariableId, VariableId)> {
        match (self.2, self.3) {
            (Mark::Tail, Mark::Head) => Some((self.0, self.1)),
            (Mark::Head, Mark::Tail) => Some((self.1, self.0)),
            _ => None,
        }
    }

    /// Whether both marks are heads.
    pub fn is_bidirected(self) -> bool {
        self.2 == Mark::Head && self.3 == Mark::Head
    }

    /// Elapsed study ticks, preserving positive self-history.
    pub fn lag(self) -> Option<u64> {
        Some(self.0.tick()?.abs_diff(self.1.tick()?))
    }
}
