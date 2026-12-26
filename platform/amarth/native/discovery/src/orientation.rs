//! Synchronous collider and Meek closure without background orientations.
use std::collections::BTreeMap;

use amarth_graph::{Edge, VariableId as Id};

use crate::contract::*;
use crate::search::{Pair, Session, pair, pairs};

type Edges = BTreeMap<Pair, Edge>;
type Triples = BTreeMap<Triple, Classification>;

fn arrow(edges: &Edges, a: Id, b: Id) -> bool {
    edges.get(&pair(a, b)).and_then(|edge| edge.direction()) == Some((a, b))
}

fn undirected(edges: &Edges, a: Id, b: Id) -> bool {
    edges
        .get(&pair(a, b))
        .is_some_and(|edge| edge.direction().is_none())
}

fn noncollider(triples: &Triples, a: Id, m: Id, b: Id) -> bool {
    triples.get(&(a.min(b), m, a.max(b))) == Some(&Classification::NonCollider)
}

fn implication(
    ids: &[Id],
    edges: &Edges,
    triples: &Triples,
    x: Id,
    y: Id,
) -> Option<Rule> {
    for &z in ids {
        if arrow(edges, z, x) && noncollider(triples, z, x, y) {
            return Some(Rule::R1(z));
        }
        if arrow(edges, x, z) && arrow(edges, z, y) {
            return Some(Rule::R2(z));
        }
    }
    for (a, b) in pairs(ids) {
        if noncollider(triples, a, x, b) &&
            undirected(edges, x, a) &&
            undirected(edges, x, b) &&
            arrow(edges, a, y) &&
            arrow(edges, b, y)
        {
            return Some(Rule::R3(a, b));
        }
    }
    None
}

fn apply(
    session: &mut Session<'_>,
    edges: &mut Edges,
    triples: &Triples,
    batch: &[Witness],
) -> Result<(), Error> {
    for &Witness { from, to, .. } in batch {
        session.step()?;
        if arrow(edges, to, from) {
            return Err(Error::Conflict);
        }
        let edge = edges.get_mut(&pair(from, to)).ok_or(Error::Conflict)?;
        *edge = Edge::directed(from, to, edge.premise())
            .map_err(|_| Error::Conflict)?;
    }
    for (&(a, m, b), &class) in triples {
        session.step()?;
        if class != Classification::Collider &&
            arrow(edges, a, m) &&
            arrow(edges, b, m)
        {
            return Err(Error::Conflict);
        }
    }
    session.check_acyclic(edges)
}

pub(crate) fn orient(
    session: &mut Session<'_>,
    ids: &[Id],
    edges: &mut Edges,
    triples: &Triples,
) -> Result<Vec<Witness>, Error> {
    let mut witnesses = Vec::new();
    for (&(a, m, b), &class) in triples {
        if class == Classification::Collider {
            witnesses.push(Witness {
                from: a,
                to: m,
                rule: Rule::Collider(b),
            });
            witnesses.push(Witness {
                from: b,
                to: m,
                rule: Rule::Collider(a),
            });
        }
    }
    apply(session, edges, triples, &witnesses)?;
    loop {
        let mut batch = Vec::new();
        for (&(a, b), edge) in edges.iter() {
            if edge.direction().is_some() {
                continue;
            }
            for (from, to) in [(a, b), (b, a)] {
                session.step()?;
                if let Some(rule) = implication(ids, edges, triples, from, to)
                {
                    batch.push(Witness { from, to, rule });
                }
            }
        }
        if batch.is_empty() {
            return Ok(witnesses);
        }
        apply(session, edges, triples, &batch)?;
        witnesses.extend(batch);
    }
}
