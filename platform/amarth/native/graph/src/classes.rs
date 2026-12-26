//! Exact equivalence classes on small, unrestricted static skeletons.

use std::collections::BTreeMap;

use Mark::{Circle, Head, Tail};

use crate::separation::{Budget, Link, ancestral, links, search};
use crate::{CandidateGraph, Family, GraphError, Mark};

/// Compare every ordered-by-key pair against all other conditioning subsets.
/// A missing separator for a nonadjacent pair disproves maximality.
fn signature(
    edges: &[Link],
    n: usize,
    budget: &mut Budget,
) -> Result<Option<Vec<bool>>, GraphError> {
    let mut answers = Vec::new();
    for i in 0..n {
        for j in i + 1..n {
            let (x, y) = (1u64 << i, 1u64 << j);
            let mut maximal = edges.iter().any(|e| e.a == x && e.b == y);
            for given in 0..1u64 << n {
                if given & (x | y) != 0 {
                    continue;
                }
                let separated = search(edges, x, y, given, budget)?.is_none();
                answers.push(separated);
                maximal |= separated;
            }
            if !maximal {
                return Ok(None);
            }
        }
    }
    Ok(Some(answers))
}

fn vary(old: Mark, new: Mark, uncertain: Mark) -> Mark {
    if old == new { old } else { uncertain }
}

type Marks = Vec<(Mark, Mark)>;

fn add_member(
    classes: &mut BTreeMap<Vec<bool>, Marks>,
    key: Vec<bool>,
    edges: &[Link],
    uncertain: Mark,
) {
    classes
        .entry(key)
        .and_modify(|marks| {
            for ((a, b), edge) in marks.iter_mut().zip(edges) {
                *a = vary(*a, edge.left, uncertain);
                *b = vary(*b, edge.right, uncertain);
            }
        })
        .or_insert_with(|| edges.iter().map(|e| (e.left, e.right)).collect());
}

fn reconstruct(
    graph: &CandidateGraph,
    mut edges: Vec<Link>,
    budget: &mut Budget,
) -> Result<Vec<bool>, GraphError> {
    let pag = graph.family() == Family::Pag;
    let choices: usize = if pag { 4 } else { 2 };
    let assignments = choices.saturating_pow(
        u32::try_from(edges.len()).map_err(|_| GraphError::Budget)?,
    );
    let n = graph.variables().len();
    let queries = n * (n - 1) * (1usize << n) / 8;
    if assignments > 65536 || assignments.saturating_mul(queries) > 8_000_000 {
        return Err(GraphError::Budget);
    }
    let mut classes = BTreeMap::new();
    for assignment in 0..assignments {
        budget.spend()?;
        let mut code = assignment;
        for e in &mut edges {
            (e.left, e.right) = match code % choices {
                0 => (Head, Tail),
                1 => (Tail, Head),
                2 => (Head, Head),
                _ => (Tail, Tail),
            };
            code /= choices;
        }
        if ancestral(&edges, budget)? &&
            let Some(key) = signature(&edges, n, budget)?
        {
            add_member(
                &mut classes,
                key,
                &edges,
                if pag { Circle } else { Tail },
            );
        }
    }
    let mut matches = classes.into_iter().filter(|(_, marks)| {
        marks
            .iter()
            .copied()
            .eq(graph.edges().iter().map(|e| (e.at_left(), e.at_right())))
    });
    let (key, _) = matches.next().ok_or(GraphError::NotCanonical)?;
    if matches.next().is_some() {
        return Err(GraphError::NotCanonical);
    }
    Ok(key)
}

pub(super) fn validate(
    graph: &CandidateGraph,
    budget: &mut Budget,
) -> Result<Vec<bool>, GraphError> {
    if graph.variables().len() > 8 {
        return Err(GraphError::Budget);
    }
    if graph.variables().iter().any(|v| v.id().tick().is_some()) {
        return Err(GraphError::Incompatible);
    }
    let edges = links(graph)?;
    if graph.family() == Family::Mag {
        if !ancestral(&edges, budget)? {
            return Err(GraphError::Incompatible);
        }
        signature(&edges, graph.variables().len(), budget)?
            .ok_or(GraphError::NotCanonical)
    } else {
        reconstruct(graph, edges, budget)
    }
}
