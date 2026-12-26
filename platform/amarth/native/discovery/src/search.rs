//! Frozen-depth skeleton and conservative separator search.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{
    CandidateGraph, Edge, Family, Limits, Mark, Role, VariableId as Id,
};

use crate::contract::*;
use crate::{orientation, subsets};

pub(crate) type Pair = (Id, Id);

pub(crate) fn pair(a: Id, b: Id) -> Pair {
    (a.min(b), a.max(b))
}

pub(crate) struct Session<'a> {
    pub(super) request: &'a Request,
    pub(super) evidence: &'a mut dyn Evidence,
    pub(super) cost: Cost,
    pub(super) tests: BTreeMap<Query, Decision>,
}

impl Session<'_> {
    pub(crate) fn step(&mut self) -> Result<(), Error> {
        self.evidence.check(self.request).map_err(Error::Stopped)?;
        if self.cost.steps >= self.request.budget.steps.min(1_000_000) {
            return Err(Error::Incomplete(self.cost));
        }
        self.cost.steps += 1;
        Ok(())
    }

    pub(super) fn test(
        &mut self,
        (left, right): Pair,
        given: &[Id],
    ) -> Result<bool, Error> {
        self.step()?;
        let query = Query {
            left,
            right,
            given: given.to_vec(),
        };
        if let Some(decision) = self.tests.get(&query) {
            self.cost.reused += 1;
            return Ok(*decision == Decision::Independent);
        }
        if self.cost.attempted >= self.request.budget.tests.min(65_536) {
            return Err(Error::Incomplete(self.cost));
        }
        self.cost.attempted += 1;
        self.cost.deepest =
            Some(self.cost.deepest.unwrap_or_default().max(given.len()));
        let result = self.evidence.test(&query);
        self.evidence.check(self.request).map_err(Error::Stopped)?;
        let decision = result.map_err(|reason| match reason {
            Stop::Denied | Stop::Cancelled => Error::Stopped(reason),
            _ => Error::Test(reason, self.cost),
        })?;
        self.tests.insert(query, decision);
        Ok(decision == Decision::Independent)
    }

    fn pools_at_depth(
        &mut self,
        endpoints: Pair,
        pools: &[Vec<Id>; 2],
        depth: usize,
    ) -> Result<bool, Error> {
        if depth > self.request.budget.depth {
            return Err(Error::Incomplete(self.cost));
        }
        let mut removed = false;
        for pool in pools {
            subsets::visit(
                pool,
                depth,
                &mut Vec::with_capacity(depth),
                &mut |given| {
                    removed |= self.test(endpoints, given)?;
                    Ok(())
                },
            )?;
        }
        Ok(removed)
    }

    fn skeleton(
        &mut self,
        edges: &mut BTreeMap<Pair, Edge>,
    ) -> Result<(), Error> {
        for depth in 0..self.request.variables.len() {
            let mut active = false;
            let mut remove = Vec::new();
            for &endpoints in edges.keys() {
                self.step()?;
                let pools = neighborhoods(edges, endpoints);
                if pools.iter().all(|p| p.len() < depth) {
                    continue;
                }
                active = true;
                if self.pools_at_depth(endpoints, &pools, depth)? {
                    remove.push(endpoints);
                }
            }
            if !active {
                break;
            }
            for endpoints in remove {
                edges.remove(&endpoints);
            }
        }
        Ok(())
    }

    fn classify(
        &mut self,
        ids: &[Id],
        edges: &BTreeMap<Pair, Edge>,
    ) -> Result<BTreeMap<Triple, Classification>, Error> {
        let mut triples = BTreeMap::new();
        for (x, y) in pairs(ids).filter(|key| !edges.contains_key(key)) {
            self.step()?;
            let [left, right] = neighborhoods(edges, (x, y));
            let centers: Vec<_> =
                left.iter().copied().filter(|v| right.contains(v)).collect();
            if centers.is_empty() {
                continue;
            }
            let max_depth = left.len().max(right.len());
            let pools = [left, right];
            for depth in 0..=max_depth {
                self.pools_at_depth((x, y), &pools, depth)?;
            }
            let start = Query {
                left: x,
                right: y,
                given: Vec::new(),
            };
            let separators: Vec<_> = self
                .tests
                .range(start..)
                .take_while(|(q, _)| (q.left, q.right) == (x, y))
                .filter(|(_, d)| **d == Decision::Independent)
                .map(|(q, _)| &q.given)
                .collect();
            for middle in centers {
                let included =
                    separators.iter().filter(|s| s.contains(&middle)).count();
                let class = match (included, separators.len()) {
                    (0, 0) => Classification::Ambiguous,
                    (0, _) => Classification::Collider,
                    (n, total) if n == total => Classification::NonCollider,
                    _ => Classification::Ambiguous,
                };
                triples.insert((x, middle, y), class);
            }
        }
        Ok(triples)
    }
}

fn neighborhoods(edges: &BTreeMap<Pair, Edge>, (a, b): Pair) -> [Vec<Id>; 2] {
    [(a, b), (b, a)].map(|(vertex, exclude)| {
        edges
            .keys()
            .filter_map(|&(x, y)| {
                if x == vertex {
                    Some(y)
                } else if y == vertex {
                    Some(x)
                } else {
                    None
                }
            })
            .filter(|&id| id != exclude)
            .collect()
    })
}

pub(crate) fn pairs(ids: &[Id]) -> impl Iterator<Item = Pair> + '_ {
    ids.iter()
        .enumerate()
        .flat_map(|(i, &a)| ids.iter().skip(i + 1).map(move |&b| (a, b)))
}

fn validate(request: &Request) -> Result<Vec<Id>, Error> {
    if request.variables.len() > 16 {
        return Err(Error::Incomplete(Cost::default()));
    }
    if request.protocol.scope() != request.study.scope() ||
        request.output.scope() != request.study.scope() ||
        !request.premises.eligible() ||
        request.variables.iter().any(|v| {
            v.id().study() != request.study ||
                v.id().tick().is_some() ||
                v.role() != Role::Observed
        })
    {
        return Err(Error::Incompatible);
    }
    let ids: BTreeSet<_> = request.variables.iter().map(|v| v.id()).collect();
    if ids.len() != request.variables.len() {
        return Err(Error::Incompatible);
    }
    if ids.len() < 2 {
        return Err(Error::NoPairs);
    }
    Ok(ids.into_iter().collect())
}

/// Conservative PC-Stable for at most 16 observed static variables.
/// The standalone ceiling is 65,536 distinct tests and one million
/// checkpoints. Search keeps all separators at the first successful depth for
/// each pair.
pub struct PcStable;

impl<'e> Discover<dyn Evidence + 'e> for PcStable {
    type Candidate = Discovery;

    fn discover(
        &self,
        request: &Request,
        evidence: &mut (dyn Evidence + 'e),
    ) -> Result<Discovery, Error> {
        evidence.check(request).map_err(Error::Stopped)?;
        let ids = validate(request)?;
        let mut session = Session {
            request,
            evidence,
            cost: Cost::default(),
            tests: BTreeMap::new(),
        };
        let mut edges = BTreeMap::new();
        for (a, b) in pairs(&ids) {
            session.step()?;
            let edge =
                Edge::new(a, Mark::Tail, b, Mark::Tail, request.protocol)
                    .map_err(|_| Error::Incompatible)?;
            edges.insert((a, b), edge);
        }
        session.skeleton(&mut edges)?;
        let triples = session.classify(&ids, &edges)?;
        let witnesses =
            orientation::orient(&mut session, &ids, &mut edges, &triples)?;
        let graph = CandidateGraph::new(
            request.study,
            request.output,
            Family::Cpdag,
            request.variables.clone(),
            edges.into_values().collect(),
            Limits::default(),
        )
        .map_err(|_| Error::Incompatible)?;
        session.evidence.check(request).map_err(Error::Stopped)?;
        Ok(Discovery {
            graph,
            tests: session.tests,
            triples,
            witnesses,
            cost: session.cost,
            protocol: request.protocol,
            premises: request.premises,
            budget: request.budget,
        })
    }
}

impl Session<'_> {
    pub(crate) fn check_acyclic(
        &mut self,
        edges: &BTreeMap<Pair, Edge>,
    ) -> Result<(), Error> {
        self.step()?;
        let directed = edges
            .values()
            .copied()
            .filter(|e| e.direction().is_some())
            .collect();
        CandidateGraph::new(
            self.request.study,
            self.request.output,
            Family::Dag,
            self.request.variables.clone(),
            directed,
            Limits::default(),
        )
        .and_then(CandidateGraph::validate)
        .map(|_| ())
        .map_err(|_| Error::Conflict)
    }
}
