//! Conditional identification in the positive, static, single-law profile.
mod projection;

use amarth_graph::{CandidateGraph, GraphError};

use super::*;

/// Distribution of the target outcomes given an observation event in the
/// same intervention world. The exact profile and premise pins of [Query]
/// apply. Observations must be nonempty and disjoint from actions and
/// outcomes.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ConditionalQuery<'g> {
    /// Requested intervention and retained outcomes.
    pub target: Query<'g>,
    /// Observed coordinates and zero-based levels.
    pub observed: BTreeMap<VariableId, u32>,
}

/// Private rule-two exchange trace and reduced joint intervention proof.
pub struct ConditionalProof<'g> {
    original: ConditionalQuery<'g>,
    exchanges: Vec<VariableId>,
    joint: Proof<'g>,
}

/// Replay result. Only the functional exposes numerical estimation.
pub enum ConditionalVerified<'p, 'g> {
    /// All exchanges and the remaining joint formula replayed.
    Functional(ConditionalFunctional<'p, 'g>),
    /// No more exchanges apply and the reduced joint is obstructed.
    Obstruction(ConditionalObstruction<'p, 'g>),
}

/// A checked conditional distribution with its normalization event.
pub struct ConditionalFunctional<'p, 'g> {
    proof: &'p ConditionalProof<'g>,
    joint: Functional<'p, 'g>,
}

/// Negative IDC certificate restricted to the original positive
/// semi-Markovian query and the exact law and assumptions in its header.
pub struct ConditionalObstruction<'p, 'g> {
    proof: &'p ConditionalProof<'g>,
    joint: Obstruction<'p, 'g>,
}

impl ConditionalObstruction<'_, '_> {
    /// Original query before exchanging observations.
    pub fn query(&self) -> &ConditionalQuery<'_> {
        &self.proof.original
    }

    /// Replayed obstruction for the joint after all eligible exchanges.
    pub fn joint(&self) -> &Obstruction<'_, '_> {
        &self.joint
    }

    /// Ordered rule-two exchanges.
    pub fn exchanges(&self) -> &[VariableId] {
        &self.proof.exchanges
    }
}

fn reject(error: GraphError) -> Error {
    match error {
        GraphError::Budget => Error::Incomplete,
        _ => Error::InvalidProof,
    }
}

impl<'g> ConditionalQuery<'g> {
    fn validate(&self) -> Result<(), Error> {
        let vertices = self.target.validate()?;
        if self.observed.is_empty() || self.observed.len() > vertices.len() {
            return Err(Error::Invalid);
        }
        for (&node, &value) in &self.observed {
            let variable =
                self.target.graph.variable(node).ok_or(Error::Invalid)?;
            if self.target.interventions.contains_key(&node) ||
                self.target.outcomes.contains(&node) ||
                value >= levels(variable.domain())?
            {
                return Err(Error::Invalid);
            }
        }
        Ok(())
    }

    fn eligible(
        &self,
        node: VariableId,
        checks: &mut usize,
    ) -> Result<bool, Error> {
        let g = self.target.graph;
        let actions = &self.target.interventions;
        // Rule two removes all arrowheads into current actions, including
        // bidirected incidences, and outgoing directed edges of this node.
        let edges = g
            .edges()
            .iter()
            .copied()
            .filter(|e| {
                if let Some((u, v)) = e.direction() {
                    u != node && !actions.contains_key(&v)
                } else {
                    !actions.contains_key(&e.left()) &&
                        !actions.contains_key(&e.right())
                }
            })
            .collect();
        let mut limits = g.candidate().limits();
        limits.work = limits.work.min(250_000);
        // Ephemeral view of the pinned graph, never a new published revision.
        let view = CandidateGraph::new(
            g.study(),
            g.revision(),
            g.family(),
            g.variables().to_vec(),
            edges,
            limits,
        )
        .and_then(CandidateGraph::validate)
        .map_err(reject)?;
        let given: Vec<_> = actions
            .keys()
            .chain(self.observed.keys())
            .copied()
            .filter(|&v| v != node)
            .collect();
        for &outcome in &self.target.outcomes {
            *checks = checks.checked_sub(1).ok_or(Error::Incomplete)?;
            if !view.separated(node, outcome, &given).map_err(reject)? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    fn exchange(&mut self, node: VariableId) -> Result<(), Error> {
        let level = self.observed.remove(&node).ok_or(Error::InvalidProof)?;
        self.target.interventions.insert(node, level);
        Ok(())
    }

    fn joint(mut self) -> Query<'g> {
        self.target.outcomes.extend(self.observed.into_keys());
        self.target
    }
}

/// Apply rule two until no exchange remains, then identify the remaining
/// joint distribution. No joint failure is interpreted before this reduction.
/// # Errors
/// Returns profile and query errors as in [identify]. Exhausted separation
/// budgets return [Error::Incomplete], without a negative conclusion.
pub fn identify_conditional<'g>(
    q: &ConditionalQuery<'g>,
) -> Result<ConditionalProof<'g>, Error> {
    q.validate()?;
    let mut current = q.clone();
    let mut exchanges = Vec::new();
    let mut checks = 128;
    loop {
        let mut eligible = None;
        for &node in current.observed.keys() {
            if current.eligible(node, &mut checks)? {
                eligible = Some(node);
                break;
            }
        }
        let Some(node) = eligible else {
            break;
        };
        current.exchange(node)?;
        exchanges.push(node);
    }
    let joint = identify(&current.joint())?;
    Ok(ConditionalProof {
        original: q.clone(),
        exchanges,
        joint,
    })
}

/// Replay exchange eligibility from the supplied question, check maximality,
/// and independently verify the reduced joint without running IDC search.
/// # Errors
/// Rejects altered bindings, duplicate, ineligible or incomplete exchanges,
/// an invalid joint certificate and exhausted separation budgets.
pub fn verify_conditional<'p, 'g>(
    q: &ConditionalQuery<'g>,
    proof: &'p ConditionalProof<'g>,
) -> Result<ConditionalVerified<'p, 'g>, Error> {
    q.validate()?;
    if q != &proof.original {
        return Err(Error::InvalidProof);
    }
    let mut current = q.clone();
    let mut checks = 128;
    for &node in &proof.exchanges {
        if !current.observed.contains_key(&node) ||
            !current.eligible(node, &mut checks)?
        {
            return Err(Error::InvalidProof);
        }
        current.exchange(node)?;
    }
    for &node in current.observed.keys() {
        if current.eligible(node, &mut checks)? {
            return Err(Error::InvalidProof);
        }
    }
    match verify(&current.joint(), &proof.joint)? {
        Verified::Functional(joint) => {
            Ok(ConditionalVerified::Functional(ConditionalFunctional {
                proof,
                joint,
            }))
        },
        Verified::Obstruction(joint) => {
            Ok(ConditionalVerified::Obstruction(ConditionalObstruction {
                proof,
                joint,
            }))
        },
    }
}

impl ConditionalFunctional<'_, '_> {
    /// Original query before exchanging observations.
    pub fn query(&self) -> &ConditionalQuery<'_> {
        &self.proof.original
    }

    /// Ordered rule-two exchanges.
    pub fn exchanges(&self) -> &[VariableId] {
        &self.proof.exchanges
    }

    /// Return the conditional probabilities in canonical target outcome order.
    /// # Errors
    /// Propagates joint estimation failures and rejects unsupported events.
    pub fn estimate(&self, sample: Sample<'_>) -> Result<Vec<f64>, Error> {
        self.estimate_while(sample, || true)
    }

    /// Check cancellation before joint evaluation, normalization and return.
    /// # Errors
    /// As [Self::estimate], with [Error::Interrupted] on cancellation.
    pub fn estimate_while(
        &self,
        sample: Sample<'_>,
        mut active: impl FnMut() -> bool,
    ) -> Result<Vec<f64>, Error> {
        let joint = self.joint.estimate_while(sample, &mut active)?;
        let probabilities = self.normalize(joint)?;
        if !active() {
            return Err(Error::Interrupted);
        }
        Ok(probabilities)
    }

    fn normalize(&self, joint: Vec<f64>) -> Result<Vec<f64>, Error> {
        let q = self.query();
        let reduced = self.joint.query();
        let mut stride = 1_usize;
        let mut selectors = Vec::new();
        for &node in reduced.outcomes.iter().rev() {
            let variable =
                reduced.graph.variable(node).ok_or(Error::InvalidProof)?;
            let width = usize::try_from(levels(variable.domain())?)
                .map_err(|_| Error::Incomplete)?;
            if let Some(&value) = q.observed.get(&node) {
                selectors.push((
                    stride,
                    width,
                    usize::try_from(value).map_err(|_| Error::Invalid)?,
                ));
            }
            stride = stride.checked_mul(width).ok_or(Error::Incomplete)?;
        }
        if stride != joint.len() {
            return Err(Error::InvalidProof);
        }
        if selectors.is_empty() {
            return Ok(joint);
        }
        let mut result: Vec<_> = joint
            .into_iter()
            .enumerate()
            .filter_map(|(i, p)| {
                selectors
                    .iter()
                    .all(|&(s, w, v)| projection::selected(i, s, w, v))
                    .then_some(p)
            })
            .collect();
        let mass = result.iter().sum::<f64>();
        if !mass.is_finite() || mass > 1.0 + 1e-9 {
            return Err(Error::Numerical);
        }
        if mass <= 0.0 {
            return Err(Error::NoSupport);
        }
        for p in &mut result {
            *p /= mass;
        }
        Ok(result)
    }
}

#[cfg(test)]
mod tests;
