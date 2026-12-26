//! Whole-class differential reconstruction with selection explicitly excluded.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CandidateGraph, Edge, Family, GraphError, Limits, Mark};

use super::Design;
use crate::search::{Pair, Session};
use crate::{Decision, Error};

#[derive(Default)]
pub(super) struct Class {
    pub(super) marks: BTreeMap<Pair, (Mark, Mark)>,
    pub(super) assignments: usize,
    pub(super) lookups: usize,
    pub(super) compatible: usize,
}

fn proposal(
    s: &Session<'_>,
    pairs: &BTreeSet<Pair>,
    mut assignment: usize,
) -> Result<CandidateGraph, Error> {
    let r = s.request;
    let mut edges = Vec::new();
    for &(x, y) in pairs {
        let edge = match assignment % 3 {
            0 => Edge::directed(x, y, r.protocol),
            1 => Edge::directed(y, x, r.protocol),
            _ => Edge::bidirected(x, y, r.protocol),
        };
        edges.push(edge.map_err(|_| Error::Conflict)?);
        assignment /= 3;
    }
    CandidateGraph::new(
        r.study,
        r.output,
        Family::Mag,
        r.variables.clone(),
        edges,
        Limits {
            vertices: 4,
            edges: 6,
            work: 100_000,
        },
    )
    .map_err(|_| Error::Conflict)
}

pub(super) fn reconstruct(
    s: &mut Session<'_>,
    pairs: &BTreeSet<Pair>,
    d: Design,
) -> Result<Class, Error> {
    let mut result = Class::default();
    let count = 3_usize
        .checked_pow(
            u32::try_from(pairs.len()).map_err(|_| Error::Incompatible)?,
        )
        .ok_or(Error::Incomplete(s.cost))?;
    if count > d.max_assignments {
        return Err(Error::Incomplete(s.cost));
    }
    'candidate: for code in 0..count {
        s.step()?;
        result.assignments += 1;
        let g = match proposal(s, pairs, code)?.validate() {
            Ok(g) => g,
            Err(
                GraphError::NotCanonical |
                GraphError::Incompatible |
                GraphError::Cycle,
            ) => continue,
            Err(GraphError::Budget) => return Err(Error::Incomplete(s.cost)),
            Err(_) => return Err(Error::Conflict),
        };
        for (q, decision) in &s.tests {
            if result.lookups >= d.max_lookups {
                return Err(Error::Incomplete(s.cost));
            }
            result.lookups += 1;
            let separated = g
                .signature_separated(q.left, q.right, &q.given)
                .map_err(|_| Error::Incomplete(s.cost))?;
            if separated != (*decision == Decision::Independent) {
                continue 'candidate;
            }
        }
        result.compatible += 1;
        for edge in g.edges() {
            let (a, b) = (edge.at_left(), edge.at_right());
            let (x, y) = result
                .marks
                .entry((edge.left(), edge.right()))
                .or_insert((a, b));
            if *x != a {
                *x = Mark::Circle;
            }
            if *y != b {
                *y = Mark::Circle;
            }
        }
    }
    if result.compatible == 0 {
        return Err(Error::Conflict);
    }
    Ok(result)
}
