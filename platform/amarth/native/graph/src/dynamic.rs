//! Finite expansion of time-invariant structural dependencies.

use std::collections::{BTreeMap, BTreeSet};

use crate::{
    CandidateGraph, CheckedGraph, Edge, Family, GraphError, Limits, Revision,
    Study, Variable, VariableId,
};

/// A transition kernel with ordered (parent, nonnegative offset) inputs.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Transition {
    /// Untimed target definition.
    pub target: Variable,
    /// Kernel, premise and parameter manifest.
    pub kernel: Revision,
    /// Unique role occurrences in kernel input order.
    pub parents: Vec<(VariableId, u32)>,
}

/// One finite-horizon regime on a common study clock. The host resolves
/// kernels and a joint innovation law. Expansion only certifies structure.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DynamicScm {
    study: Study,
    transitions: BTreeMap<VariableId, Transition>,
    innovations: Revision,
    limits: Limits,
    edges_per_tick: usize,
}

impl DynamicScm {
    /// Bind one transition per variable, retaining simultaneous dependencies.
    ///
    /// # Errors
    ///
    /// Rejects ambiguous bindings, unknown parents, incompatible clocks,
    /// same-tick cycles and oversized templates.
    pub fn new(
        study: Study,
        transitions: Vec<Transition>,
        innovations: Revision,
        limits: Limits,
    ) -> Result<Self, GraphError> {
        limits.check(transitions.len(), 0)?;
        if innovations.scope() != study.scope() {
            return Err(GraphError::ScopeMismatch);
        }
        let mut map = BTreeMap::new();
        let mut edges_per_tick = 0usize;
        let mut same_tick = Vec::new();
        for row in transitions {
            let id = row.target.id();
            if id.study() != study || row.kernel.scope() != study.scope() {
                return Err(GraphError::ScopeMismatch);
            }
            if id.tick().is_some() {
                return Err(GraphError::Chronology);
            }
            edges_per_tick = edges_per_tick.saturating_add(row.parents.len());
            limits.check(0, edges_per_tick)?;
            let mut seen = BTreeSet::new();
            for &(parent, lag) in &row.parents {
                if !seen.insert((parent, lag)) {
                    return Err(GraphError::Conflict);
                }
                if lag == 0 {
                    same_tick.push(Edge::directed(parent, id, row.kernel)?)
                }
            }
            if map.insert(id, row).is_some() {
                return Err(GraphError::DuplicateVertex);
            }
        }
        let model = Self {
            study,
            transitions: map,
            innovations,
            limits,
            edges_per_tick,
        };
        model.check_template(same_tick)?;
        Ok(model)
    }

    fn check_template(&self, edges: Vec<Edge>) -> Result<(), GraphError> {
        if self
            .transitions
            .values()
            .flat_map(|row| &row.parents)
            .any(|(id, _)| !self.transitions.contains_key(id))
        {
            return Err(GraphError::UnknownVertex);
        }
        let variables =
            self.transitions.values().map(|row| row.target).collect();
        CandidateGraph::new(
            self.study,
            self.innovations,
            Family::Dag,
            variables,
            edges,
            self.limits,
        )?
        .validate()?;
        Ok(())
    }

    /// Joint innovation law and regime assumptions.
    pub fn innovations(&self) -> Revision {
        self.innovations
    }

    /// Resolve a kernel and its ordered arguments.
    pub fn transition(&self, id: VariableId) -> Option<&Transition> {
        self.transitions.get(&id)
    }

    fn history_variables(
        &self,
        history: &[VariableId],
    ) -> Result<BTreeMap<VariableId, Variable>, GraphError> {
        let mut variables = BTreeMap::new();
        for &key in history {
            if key.study() != self.study {
                return Err(GraphError::ScopeMismatch);
            }
            if !matches!(key.tick(),Some(t) if t<0) {
                return Err(GraphError::Chronology);
            }
            let base = VariableId::new(self.study, key.key())?;
            let variable = self
                .transition(base)
                .ok_or(GraphError::UnknownVertex)?
                .target;
            if variables
                .insert(
                    key,
                    Variable::new(key, variable.domain(), variable.role())?,
                )
                .is_some()
            {
                return Err(GraphError::DuplicateVertex);
            }
        }
        Ok(variables)
    }

    /// Expand ticks zero through horizon minus one. Supplied history becomes
    /// explicit initial vertices. No stationary extrapolation supplies missing
    /// data.
    ///
    /// # Errors
    ///
    /// Rejects unavailable history, mixed scopes and oversized expansions.
    pub fn unroll(
        &self,
        revision: Revision,
        horizon: u32,
        history: &[VariableId],
    ) -> Result<CheckedGraph, GraphError> {
        if horizon == 0 {
            return Err(GraphError::InvalidValue);
        }
        if revision.scope() != self.study.scope() {
            return Err(GraphError::ScopeMismatch);
        }
        let ticks =
            usize::try_from(horizon).map_err(|_| GraphError::Budget)?;
        let vertices = ticks
            .saturating_mul(self.transitions.len())
            .saturating_add(history.len());
        let count = ticks.saturating_mul(self.edges_per_tick);
        self.limits.check(vertices, count)?;
        let mut variables = self.history_variables(history)?;
        let mut edges = Vec::with_capacity(count);
        for tick in 0..i64::from(horizon) {
            for row in self.transitions.values() {
                let id = row.target.id().at(tick);
                variables.insert(
                    id,
                    Variable::new(id, row.target.domain(), row.target.role())?,
                );
                for &(parent, lag) in &row.parents {
                    let start = tick - i64::from(lag);
                    let source = parent.at(start);
                    if start < 0 && !variables.contains_key(&source) {
                        return Err(GraphError::Chronology);
                    }
                    edges.push(Edge::directed(source, id, row.kernel)?);
                }
            }
        }
        CandidateGraph::new(
            self.study,
            revision,
            Family::Dag,
            variables.into_values().collect(),
            edges,
            self.limits,
        )?
        .validate()
    }
}
