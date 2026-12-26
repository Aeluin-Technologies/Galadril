//! Candidate assembly and family checks.

use std::collections::{BTreeMap, VecDeque};

use crate::{
    Edge, Family, GraphError, Revision, Role, Study, Variable, VariableId,
};

/// Admission limits for sparse graph validation and exhaustive checks.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Limits {
    /// Vertex count including isolates.
    pub vertices: usize,
    /// Marked edge count including both parts of bows.
    pub edges: usize,
    /// Primitive operations in exhaustive validation.
    pub work: u64,
}

impl Limits {
    pub(crate) fn check(
        self,
        vertices: usize,
        edges: usize,
    ) -> Result<(), GraphError> {
        if vertices > self.vertices.min(65536) ||
            edges > self.edges.min(262144)
        {
            return Err(GraphError::Budget);
        }
        Ok(())
    }
}
impl Default for Limits {
    fn default() -> Self {
        Self {
            vertices: 4096,
            edges: 65536,
            work: 1_000_000,
        }
    }
}

/// A scoped hypothesis. No structural conclusions follow until validation.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CandidateGraph {
    study: Study,
    revision: Revision,
    family: Family,
    variables: Vec<Variable>,
    edges: Vec<Edge>,
    limits: Limits,
}

impl CandidateGraph {
    /// Assemble a sparse candidate, retaining isolates and parallel edge
    /// kinds.
    ///
    /// # Errors
    ///
    /// Rejects missing or duplicate vertices, unknown endpoints, mismatched
    /// cuts and inputs exceeding configured or absolute limits.
    pub fn new(
        study: Study,
        revision: Revision,
        family: Family,
        mut variables: Vec<Variable>,
        mut edges: Vec<Edge>,
        limits: Limits,
    ) -> Result<Self, GraphError> {
        limits.check(variables.len(), edges.len())?;
        if revision.scope() != study.scope() ||
            variables.iter().any(|v| v.id().study() != study) ||
            edges.iter().any(|e| e.left().study() != study)
        {
            return Err(GraphError::ScopeMismatch);
        }
        if variables.is_empty() {
            return Err(GraphError::InvalidValue);
        }
        variables.sort_unstable();
        if variables
            .windows(2)
            .any(|p| matches!(p,[a,b] if a.id()==b.id()))
        {
            return Err(GraphError::DuplicateVertex);
        }
        edges.sort_unstable();
        let candidate = Self {
            study,
            revision,
            family,
            variables,
            edges,
            limits,
        };
        for edge in &candidate.edges {
            candidate.vertex_index(edge.left())?;
            candidate.vertex_index(edge.right())?;
        }
        Ok(candidate)
    }

    fn vertex_index(&self, key: VariableId) -> Result<usize, GraphError> {
        self.variables
            .binary_search_by_key(&key, |v| v.id())
            .map_err(|_| GraphError::UnknownVertex)
    }

    /// Study and admitted cut.
    pub fn study(&self) -> Study {
        self.study
    }

    /// Immutable graph pin.
    pub fn revision(&self) -> Revision {
        self.revision
    }

    /// Requested family.
    pub fn family(&self) -> Family {
        self.family
    }

    /// Variables sorted by resolved key.
    pub fn variables(&self) -> &[Variable] {
        &self.variables
    }

    /// Canonical edge sequence.
    pub fn edges(&self) -> &[Edge] {
        &self.edges
    }

    /// Resolve a scoped coordinate.
    pub fn variable(&self, id: VariableId) -> Option<&Variable> {
        self.variables.get(self.vertex_index(id).ok()?)
    }

    /// Admission limits.
    pub fn limits(&self) -> Limits {
        self.limits
    }

    /// Check family invariants without repairing or orienting the candidate.
    ///
    /// # Errors
    ///
    /// Rejects conflicts, cycles, unsupported designs and unchecked classes.
    pub fn validate(self) -> Result<CheckedGraph, GraphError> {
        self.check_pairs()?;
        if self.family != Family::Dag &&
            self.variables.iter().any(|v| {
                matches!(
                    v.role(),
                    Role::Selection | Role::Hidden | Role::Noise
                )
            })
        {
            return Err(GraphError::Incompatible);
        }
        let mut budget = crate::separation::Budget::new(&self);
        let initial = budget.0;
        let (order, signature) = match self.family {
            Family::Dag | Family::Admg => (Some(self.order()?), None),
            Family::Pag | Family::Cpdag | Family::Mag => {
                (None, Some(crate::classes::validate(&self, &mut budget)?))
            },
        };
        Ok(CheckedGraph {
            receipt: Receipt {
                revision: self.revision,
                order,
                signature,
                work: initial - budget.0,
            },
            candidate: self,
        })
    }

    fn check_pairs(&self) -> Result<(), GraphError> {
        for group in self
            .edges
            .chunk_by(|x, y| x.left() == y.left() && x.right() == y.right())
        {
            match group {
                [_] => (),
                [a, b]
                    if self.family == Family::Admg &&
                        (a.is_bidirected() && b.direction().is_some() ||
                            b.is_bidirected() &&
                                a.direction().is_some()) => {},
                _ => return Err(GraphError::Conflict),
            }
        }
        Ok(())
    }

    fn order(&self) -> Result<Vec<VariableId>, GraphError> {
        let mut nodes: BTreeMap<_, _> = self
            .variables
            .iter()
            .map(|v| (v.id(), (0usize, Vec::new())))
            .collect();
        for edge in &self.edges {
            if self.family == Family::Admg && edge.is_bidirected() {
                continue;
            }
            let (source, target) =
                edge.direction().ok_or(GraphError::Incompatible)?;
            if source.tick().is_some() != target.tick().is_some() ||
                source.tick() > target.tick()
            {
                return Err(GraphError::Chronology);
            }
            nodes
                .get_mut(&source)
                .ok_or(GraphError::UnknownVertex)?
                .1
                .push(target);
            nodes.get_mut(&target).ok_or(GraphError::UnknownVertex)?.0 += 1;
        }
        let mut ready: VecDeque<_> = nodes
            .iter()
            .filter_map(|(&k, (n, _))| (*n == 0).then_some(k))
            .collect();
        let mut order = Vec::with_capacity(nodes.len());
        while let Some(key) = ready.pop_front() {
            order.push(key);
            let children = std::mem::take(
                &mut nodes.get_mut(&key).ok_or(GraphError::UnknownVertex)?.1,
            );
            for child in children {
                let (degree, _) =
                    nodes.get_mut(&child).ok_or(GraphError::UnknownVertex)?;
                *degree = degree.checked_sub(1).ok_or(GraphError::Conflict)?;
                if *degree == 0 {
                    ready.push_back(child)
                }
            }
        }
        if order.len() != nodes.len() {
            return Err(GraphError::Cycle);
        }
        self.verify_order(&order)?;
        Ok(order)
    }
}

/// Validation witness held together with its complete canonical input.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Receipt {
    revision: Revision,
    order: Option<Vec<VariableId>>,
    signature: Option<Vec<bool>>,
    work: u64,
}
impl Receipt {
    /// Exhaustive work units consumed beyond sparse validation.
    pub fn work(&self) -> u64 {
        self.work
    }

    /// Complete separation vector for MAGs and checked equivalence classes.
    pub fn signature(&self) -> Option<&[bool]> {
        self.signature.as_deref()
    }

    /// Pinned graph revision.
    pub fn revision(&self) -> Revision {
        self.revision
    }
}

/// Immutable structural evidence. Scientific premises remain conditional.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CheckedGraph {
    candidate: CandidateGraph,
    receipt: Receipt,
}
impl CheckedGraph {
    /// Complete input including all dependency pins.
    pub fn candidate(&self) -> &CandidateGraph {
        &self.candidate
    }

    /// Study and admitted cut.
    pub fn study(&self) -> Study {
        self.candidate.study()
    }

    /// Immutable graph pin.
    pub fn revision(&self) -> Revision {
        self.candidate.revision()
    }

    /// Verified family.
    pub fn family(&self) -> Family {
        self.candidate.family()
    }

    /// Canonical vertices including isolates.
    pub fn variables(&self) -> &[Variable] {
        self.candidate.variables()
    }

    /// Canonical marked edges.
    pub fn edges(&self) -> &[Edge] {
        self.candidate.edges()
    }

    /// Resolve one coordinate.
    pub fn variable(&self, id: VariableId) -> Option<&Variable> {
        self.candidate.variable(id)
    }

    /// Order of the directed part, unavailable for equivalence classes.
    pub fn topological_order(&self) -> Option<&[VariableId]> {
        self.receipt.order.as_deref()
    }

    /// Validation witness.
    pub fn receipt(&self) -> &Receipt {
        &self.receipt
    }
}

impl CandidateGraph {
    /// Independently verify a permutation and strict rank increase on all
    /// directed edges. This check alone does not certify family semantics.
    ///
    /// # Errors
    ///
    /// Rejects missing or duplicated vertices, unknown endpoints and
    /// non-increasing directed edges.
    pub fn verify_order(
        &self,
        order: &[VariableId],
    ) -> Result<(), GraphError> {
        if !matches!(self.family, Family::Dag | Family::Admg) {
            return Err(GraphError::Incompatible);
        }
        if order.len() != self.variables.len() {
            return Err(GraphError::Conflict);
        }
        let ranks: BTreeMap<_, _> = order
            .iter()
            .enumerate()
            .map(|(index, &id)| (id, index))
            .collect();
        if !ranks
            .keys()
            .copied()
            .eq(self.variables.iter().map(|v| v.id()))
        {
            return Err(GraphError::Conflict);
        }
        let rank =
            |key| ranks.get(&key).copied().ok_or(GraphError::UnknownVertex);
        for edge in &self.edges {
            if self.family == Family::Admg && edge.is_bidirected() {
                continue;
            }
            let (source, target) =
                edge.direction().ok_or(GraphError::Incompatible)?;
            if !crate::rank::advances(
                rank(source)?,
                rank(target)?,
                order.len(),
            ) {
                return Err(GraphError::Cycle);
            }
        }
        Ok(())
    }
}

impl CheckedGraph {
    /// Bind the entire canonical request and replay validation. Ordered
    /// witnesses additionally pass a rank-based independent acyclicity check.
    ///
    /// # Errors
    ///
    /// Rejects mismatched inputs and any divergence of the replayed receipt.
    pub fn verify(&self, input: &CandidateGraph) -> Result<(), GraphError> {
        if self.candidate() != input {
            return Err(GraphError::Conflict);
        }
        if let Some(order) = self.topological_order() {
            input.verify_order(order)?
        }
        if input.clone().validate()?.receipt() != self.receipt() {
            return Err(GraphError::Conflict);
        }
        Ok(())
    }
}
