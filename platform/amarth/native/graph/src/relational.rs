//! One-hop bipartite schema with explicit relationship support.

use std::collections::{BTreeMap, BTreeSet};

use crate::{
    CandidateGraph, CheckedGraph, Domain, Edge, Family, GraphError, Limits,
    Revision, Study, Variable, VariableId,
};

/// Maximum incident relationship count at one role.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Cardinality {
    /// Optional singleton.
    One,
    /// Unrestricted within admission limits.
    Many,
}

/// A single substantive attribute for an admitted entity occurrence.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Member {
    /// Entity at the end of the relational path.
    Terminal(Revision, Variable),
    /// Entity whose attribute receives the dependency.
    Base(Revision, Variable),
}

/// Role-labeled relationship instance.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Relationship {
    /// Stable relationship occurrence.
    pub occurrence: Revision,
    /// Source entity reference.
    pub terminal: Revision,
    /// Perspective entity reference.
    pub base: Revision,
}

/// Finite input skeleton. Distinct member coordinates include isolates.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Skeleton {
    /// Immutable skeleton pin.
    pub revision: Revision,
    /// Manifest of role-resolved attributes.
    pub members: Vec<Member>,
    /// Relationship occurrences.
    pub links: Vec<Relationship>,
}

/// One path from each base to its related terminal entities.
/// Role and attribute definitions are fixed by a trusted schema revision.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct RelationalRule {
    /// Typed schema and legal role path.
    pub schema: Revision,
    /// Dependency rule and premise pin.
    pub dependency: Revision,
    /// Terminal attribute domain.
    pub terminal: Domain,
    /// Base attribute domain.
    pub base: Domain,
    /// Maximum links at the terminal role.
    pub terminal_cardinality: Cardinality,
    /// Maximum links at the base role.
    pub base_cardinality: Cardinality,
}

/// One verified finite grounding. No guarantee about other skeletons.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Grounding {
    rule: RelationalRule,
    skeleton: Revision,
    graph: CheckedGraph,
    supports: BTreeMap<(VariableId, VariableId), Revision>,
}

impl Grounding {
    /// Canonical graph with shared occurrences retained.
    pub fn graph(&self) -> &CheckedGraph {
        &self.graph
    }

    /// Relationship supporting a directed ground dependency.
    pub fn support(
        &self,
        source: VariableId,
        target: VariableId,
    ) -> Option<Revision> {
        self.supports.get(&(source, target)).copied()
    }

    /// Exact schema and dependency.
    pub fn rule(&self) -> RelationalRule {
        self.rule
    }

    /// Input skeleton revision.
    pub fn skeleton(&self) -> Revision {
        self.skeleton
    }
}

struct RoleIndex {
    members: BTreeMap<Revision, VariableId>,
    used: BTreeSet<Revision>,
}

impl RoleIndex {
    fn new() -> Self {
        Self {
            members: BTreeMap::new(),
            used: BTreeSet::new(),
        }
    }

    fn resolve(
        &mut self,
        key: Revision,
        cardinality: Cardinality,
    ) -> Result<VariableId, GraphError> {
        let id = self
            .members
            .get(&key)
            .copied()
            .ok_or(GraphError::UnknownVertex)?;
        if cardinality == Cardinality::One && !self.used.insert(key) {
            return Err(GraphError::Conflict);
        }
        Ok(id)
    }
}

impl RelationalRule {
    /// Ground a single-role path with no repeated pair or synthetic entities.
    ///
    /// # Errors
    ///
    /// Rejects missing or reused entities, unresolved roles, incompatible
    /// domains, conflicting edges, scope errors and cardinality violations.
    pub fn ground(
        self,
        study: Study,
        revision: Revision,
        skeleton: &Skeleton,
        limits: Limits,
    ) -> Result<Grounding, GraphError> {
        limits.check(skeleton.members.len(), skeleton.links.len())?;
        if [self.schema, self.dependency, skeleton.revision, revision]
            .iter()
            .any(|pin| pin.scope() != study.scope())
        {
            return Err(GraphError::ScopeMismatch);
        }
        let mut terminals = RoleIndex::new();
        let mut bases = RoleIndex::new();
        let mut keys = BTreeSet::new();
        let mut variables = Vec::with_capacity(skeleton.members.len());
        for &member in &skeleton.members {
            let (entity, v, domain, index) = match member {
                Member::Terminal(key, v) => {
                    (key, v, self.terminal, &mut terminals)
                },
                Member::Base(key, v) => (key, v, self.base, &mut bases),
            };
            if entity.scope() != study.scope() || v.id().study() != study {
                return Err(GraphError::ScopeMismatch);
            }
            if v.domain() != domain || v.id().tick().is_some() {
                return Err(GraphError::Incompatible);
            }
            if !keys.insert(entity.key()) {
                return Err(GraphError::DuplicateVertex);
            }
            index.members.insert(entity, v.id());
            variables.push(v);
        }
        let mut supports = BTreeMap::new();
        let mut edges = Vec::with_capacity(skeleton.links.len());
        for link in &skeleton.links {
            if link.occurrence.scope() != study.scope() {
                return Err(GraphError::ScopeMismatch);
            }
            let source =
                terminals.resolve(link.terminal, self.terminal_cardinality)?;
            let target = bases.resolve(link.base, self.base_cardinality)?;
            if !keys.insert(link.occurrence.key()) ||
                supports.insert((source, target), link.occurrence).is_some()
            {
                return Err(GraphError::Conflict);
            }
            edges.push(Edge::directed(source, target, self.dependency)?);
        }
        let graph = CandidateGraph::new(
            study,
            revision,
            Family::Dag,
            variables,
            edges,
            limits,
        )?
        .validate()?;
        Ok(Grounding {
            rule: self,
            skeleton: skeleton.revision,
            graph,
            supports,
        })
    }
}
