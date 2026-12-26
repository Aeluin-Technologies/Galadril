//! Finite reference checker. A bit represents one validated occurrence.

use crate::{
    CandidateGraph, CheckedGraph, Family, GraphError, Mark, VariableId,
};

pub(super) struct Budget(pub u64);
impl Budget {
    pub fn new(graph: &CandidateGraph) -> Self {
        Self(graph.limits().work.min(50_000_000))
    }

    pub fn spend(&mut self) -> Result<(), GraphError> {
        self.0 = self.0.checked_sub(1).ok_or(GraphError::Budget)?;
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub(super) struct Link {
    pub a: u64,
    pub b: u64,
    pub left: Mark,
    pub right: Mark,
}

impl Link {
    fn from(self, x: u64) -> Option<(u64, Mark, Mark)> {
        if x == self.a {
            Some((self.b, self.left, self.right))
        } else if x == self.b {
            Some((self.a, self.right, self.left))
        } else {
            None
        }
    }

    fn direction(self) -> Option<(u64, u64)> {
        match (self.left, self.right) {
            (Mark::Head, Mark::Tail) => Some((self.b, self.a)),
            (Mark::Tail, Mark::Head) => Some((self.a, self.b)),
            _ => None,
        }
    }
}

fn occurrence(g: &CandidateGraph, id: VariableId) -> Result<u64, GraphError> {
    if g.variables().len() > 63 {
        return Err(GraphError::Budget);
    }
    let i = g
        .variables()
        .binary_search_by_key(&id, |v| v.id())
        .map_err(|_| GraphError::UnknownVertex)?;
    Ok(1u64 << i)
}

pub(super) fn links(g: &CandidateGraph) -> Result<Vec<Link>, GraphError> {
    if g.variables().len() > 63 {
        return Err(GraphError::Budget);
    }
    g.edges()
        .iter()
        .map(|e| {
            Ok(Link {
                a: occurrence(g, e.left())?,
                b: occurrence(g, e.right())?,
                left: e.at_left(),
                right: e.at_right(),
            })
        })
        .collect()
}

fn ancestors(
    edges: &[Link],
    mut set: u64,
    budget: &mut Budget,
) -> Result<u64, GraphError> {
    loop {
        let start = set;
        for edge in edges {
            budget.spend()?;
            if let Some((parent, child)) = edge.direction() &&
                child & set != 0
            {
                set |= parent;
            }
        }
        if start == set {
            return Ok(set);
        }
    }
}

/// Check the arrowhead constraint in both directions. A directed cycle
/// necessarily puts a head on an ancestor of the other endpoint.
pub(super) fn ancestral(
    edges: &[Link],
    budget: &mut Budget,
) -> Result<bool, GraphError> {
    let mut undirected = 0;
    let mut heads = 0;
    for e in edges {
        if e.left == Mark::Circle || e.right == Mark::Circle {
            return Ok(false);
        }
        if e.left == Mark::Tail && e.right == Mark::Tail {
            undirected |= e.a | e.b
        }
        for (x, y, mark) in [(e.a, e.b, e.left), (e.b, e.a, e.right)] {
            if mark == Mark::Head {
                heads |= x;
                if ancestors(edges, y, budget)? & x != 0 {
                    return Ok(false);
                }
            }
        }
    }
    Ok(heads & undirected == 0)
}

struct Search<'a> {
    edges: &'a [Link],
    target: u64,
    conditioned: u64,
    active: u64,
    path: Vec<usize>,
    budget: &'a mut Budget,
}

impl Search<'_> {
    // Recursion visits a new bit at each step, at most 63 frames.
    fn connects(
        &mut self,
        x: u64,
        seen: u64,
        incoming: Option<Mark>,
    ) -> Result<bool, GraphError> {
        for (index, e) in self.edges.iter().enumerate() {
            self.budget.spend()?;
            let Some((next, at_x, at_next)) = e.from(x) else {
                continue;
            };
            if next & seen != 0 {
                continue;
            }
            if let Some(previous) = incoming {
                let collider = previous == Mark::Head && at_x == Mark::Head;
                if (collider && self.active & x == 0) ||
                    (!collider && self.conditioned & x != 0)
                {
                    continue;
                }
            }
            self.path.push(index);
            if next == self.target ||
                self.connects(next, seen | next, Some(at_next))?
            {
                return Ok(true);
            }
            self.path.pop();
        }
        Ok(false)
    }
}

pub(super) fn search(
    edges: &[Link],
    x: u64,
    y: u64,
    given: u64,
    budget: &mut Budget,
) -> Result<Option<Vec<usize>>, GraphError> {
    budget.spend()?;
    let active = ancestors(edges, given, budget)?;
    let mut search = Search {
        edges,
        target: y,
        conditioned: given,
        active,
        path: Vec::new(),
        budget,
    };
    Ok(search.connects(x, x, None)?.then_some(search.path))
}

impl CheckedGraph {
    /// Return the ordered edge indices of an active simple path. Absence means
    /// the complete bounded search established d- or m-separation.
    ///
    /// # Errors
    ///
    /// Rejects ambiguous classes, unknown or overlapping coordinates, graphs
    /// above 63 vertices and incomplete searches.
    pub fn connecting_path(
        &self,
        x: VariableId,
        y: VariableId,
        given: &[VariableId],
    ) -> Result<Option<Vec<usize>>, GraphError> {
        if !matches!(self.family(), Family::Dag | Family::Admg | Family::Mag) {
            return Err(GraphError::Incompatible);
        }
        let g = self.candidate();
        let (a, b, set) = coordinates(g, x, y, given)?;
        search(&links(g)?, a, b, set, &mut Budget::new(g))
    }

    /// Check d-separation for DAGs and m-separation for ADMGs and MAGs.
    ///
    /// # Errors
    ///
    /// See [Self::connecting_path]. Exhaustion never establishes separation.
    pub fn separated(
        &self,
        x: VariableId,
        y: VariableId,
        given: &[VariableId],
    ) -> Result<bool, GraphError> {
        Ok(self.connecting_path(x, y, given)?.is_none())
    }
}

fn coordinates(
    g: &CandidateGraph,
    x: VariableId,
    y: VariableId,
    given: &[VariableId],
) -> Result<(u64, u64, u64), GraphError> {
    let a = occurrence(g, x)?;
    let b = occurrence(g, y)?;
    if a == b || given.len() > g.variables().len() {
        return Err(GraphError::InvalidValue);
    }
    let mut set = 0;
    for &key in given {
        let z = occurrence(g, key)?;
        if z & (set | a | b) != 0 {
            return Err(GraphError::InvalidValue);
        }
        set |= z;
    }
    Ok((a, b, set))
}

impl CheckedGraph {
    /// Look up a certified separation in a static MAG, CPDAG or PAG.
    /// For a class, the result holds across the entire verified class.
    /// This does not select a representative or assert absence of selection.
    ///
    /// # Errors
    ///
    /// Rejects missing signatures, unresolved endpoints, overlap, and
    /// duplicate or excessive conditioning coordinates.
    pub fn signature_separated(
        &self,
        x: VariableId,
        y: VariableId,
        given: &[VariableId],
    ) -> Result<bool, GraphError> {
        let answers =
            self.receipt().signature().ok_or(GraphError::Incompatible)?;
        let n = self.variables().len();
        if !(2..=8).contains(&n) || given.len() > n - 2 {
            return Err(GraphError::InvalidValue);
        }
        let (a, b, set) = coordinates(self.candidate(), x, y, given)?;
        let left = usize::try_from(a.min(b).trailing_zeros())
            .map_err(|_| GraphError::InvalidValue)?;
        let right = usize::try_from(a.max(b).trailing_zeros())
            .map_err(|_| GraphError::InvalidValue)?;
        // Count complete earlier rows of the strict upper triangle.
        let pair =
            (0..left).map(|i| n - i - 1).sum::<usize>() + (right - left - 1);
        // Delete the two fixed zero bits, preserving the original order of
        // all other coordinates and therefore ascending mask order.
        let subset = (0..n)
            .rev()
            .filter(|&i| i != left && i != right)
            .fold(0usize, |mask, i| {
                (mask << 1) | usize::from(set & (1 << i) != 0)
            });
        let index =
            crate::rank::signature_index(pair, 1usize << (n - 2), subset)
                .ok_or(GraphError::NotCanonical)?;
        answers.get(index).copied().ok_or(GraphError::NotCanonical)
    }
}
