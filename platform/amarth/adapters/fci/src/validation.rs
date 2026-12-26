//! Method-specific matrix decoding and structural checks.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CandidateGraph, GraphError, Mark, Role};

use super::*;

fn bind(p: &Profile, f: &Frame<'_>) -> Result<(), Error> {
    let worker = match p.method {
        Method::Pc => ("pc", "0.1.4.8"),
        Method::Fci => ("fci", "0.1.4.8"),
        Method::Rfci => ("rfci", "2.7-11"),
    };
    if (f.entry, f.version) != worker ||
        p != &f.profile ||
        p.protocol.scope() != p.study.scope() ||
        p.output.scope() != p.study.scope()
    {
        return Err(Error::Binding);
    }
    let a = p.premises;
    if [
        a.markov,
        a.acyclic,
        a.independent_units,
        a.faithful,
        a.valid_ci,
    ]
    .into_iter()
    .any(|v| v != Some(true)) ||
        p.selection == Selection::Unknown ||
        matches!(p.selection,Selection::Fixed(r) if r.scope()!=p.study.scope()) ||
        (p.method == Method::Pc &&
            (a.sufficient != Some(true) ||
                p.selection != Selection::Absent))
    {
        return Err(Error::Design);
    }
    let n = p.variables.len();
    if n < 2 {
        return Err(Error::NoEvidence);
    }
    if n > 256.min(p.limits.vertices) {
        return Err(Error::Budget);
    }
    if p.variables.iter().any(|v| {
        v.id().study() != p.study ||
            v.id().tick().is_some() ||
            v.role() != Role::Observed
    }) || p
        .variables
        .iter()
        .map(|v| v.id())
        .collect::<BTreeSet<_>>()
        .len() !=
        n
    {
        return Err(Error::Layout);
    }
    match f.completion {
        Completion::Failed => Err(Error::Worker),
        Completion::NoEvidence => Err(Error::NoEvidence),
        _ => Ok(()),
    }
}

fn mark(method: Method, value: i8) -> Result<Mark, Error> {
    match (method, value) {
        (Method::Rfci, 1) | (Method::Fci, 2) => Ok(Mark::Circle),
        (Method::Rfci, 2) | (Method::Fci | Method::Pc, 1) => Ok(Mark::Head),
        (Method::Rfci, 3) | (Method::Fci | Method::Pc, -1) => Ok(Mark::Tail),
        _ => Err(Error::Layout),
    }
}

fn decode(p: &Profile, f: &Frame<'_>) -> Result<Vec<Edge>, Error> {
    let n = p.variables.len();
    if f.matrix.len() != n || f.matrix.iter().any(|r| r.len() != n) {
        return Err(Error::Layout);
    }
    let mut edges = Vec::new();
    for (i, x) in p.variables.iter().enumerate() {
        let row = f.matrix.get(i).ok_or(Error::Layout)?;
        if row.get(i) != Some(&0) {
            return Err(Error::Layout);
        }
        for (j, y) in p.variables.iter().enumerate().skip(i + 1) {
            let a = *row.get(j).ok_or(Error::Layout)?;
            let b = *f
                .matrix
                .get(j)
                .and_then(|r| r.get(i))
                .ok_or(Error::Layout)?;
            if (a, b) == (0, 0) {
                continue;
            }
            if edges.len() >= p.limits.edges {
                return Err(Error::Budget);
            }
            let (left, right) = if p.method == Method::Rfci {
                (b, a)
            } else {
                (a, b)
            };
            edges.push(
                Edge::new(
                    x.id(),
                    mark(p.method, left)?,
                    y.id(),
                    mark(p.method, right)?,
                    p.protocol,
                )
                .map_err(|_| Error::Layout)?,
            );
        }
    }
    edges.sort_unstable();
    Ok(edges)
}

fn cross_check(f: &Frame<'_>, edges: &[Edge]) -> Result<(), Error> {
    match (&f.edge_list, f.profile.method) {
        (Some(list), Method::Fci) if list.len() == edges.len() => {
            let mut independent = Vec::with_capacity(list.len());
            for &(edge, properties) in list {
                if properties.is_some() != edge.direction().is_some() {
                    return Err(Error::Evidence);
                }
                independent.push(edge)
            }
            independent.sort_unstable();
            if independent != edges {
                return Err(Error::Evidence);
            }
            Ok(())
        },
        (None, Method::Pc | Method::Rfci) => Ok(()),
        _ => Err(Error::Evidence),
    }
}

type Pair = (VariableId, VariableId);
fn pair(x: VariableId, y: VariableId) -> Pair {
    (x.min(y), x.max(y))
}

fn witnesses(f: &Frame<'_>, edges: &[Edge]) -> Result<bool, Error> {
    let ids: BTreeSet<_> =
        f.profile.variables.iter().map(|v| v.id()).collect();
    let adjacent: BTreeSet<_> =
        edges.iter().map(|e| (e.left(), e.right())).collect();
    let separators = f.separators.as_deref().unwrap_or_default();
    if separators.len() > 65_536 || f.ambiguous.len() > 65_536 {
        return Err(Error::Budget);
    }
    for &(x, m, y) in &f.ambiguous {
        if x == y ||
            !adjacent.contains(&pair(x, m)) ||
            !adjacent.contains(&pair(m, y)) ||
            adjacent.contains(&pair(x, y))
        {
            return Err(Error::Evidence);
        }
    }
    let mut receipts: BTreeMap<Pair, BTreeSet<VariableId>> = BTreeMap::new();
    let mut ambiguous = !f.ambiguous.is_empty();
    let mut remaining = 262_144_usize;
    for s in separators {
        remaining =
            remaining.checked_sub(s.given.len()).ok_or(Error::Budget)?;
        let key = pair(s.x, s.y);
        let given: BTreeSet<_> = s.given.iter().copied().collect();
        if s.x == s.y ||
            !ids.contains(&s.x) ||
            !ids.contains(&s.y) ||
            adjacent.contains(&key) ||
            !given.is_subset(&ids) ||
            given.len() != s.given.len() ||
            given.contains(&s.x) ||
            given.contains(&s.y)
        {
            return Err(Error::Evidence);
        }
        if let Some(old) = receipts.get(&key) {
            ambiguous |= old.symmetric_difference(&given).any(|&m| {
                adjacent.contains(&pair(s.x, m)) &&
                    adjacent.contains(&pair(s.y, m))
            });
        } else {
            receipts.insert(key, given);
        }
    }
    Ok(ambiguous)
}

fn check_class(
    f: &Frame<'_>,
    edges: &[Edge],
    ambiguous: bool,
) -> Result<CheckedGraph, Abstain> {
    let p = &f.profile;
    if f.completion == Completion::Truncated ||
        p.path.is_some() ||
        p.depth.is_some()
    {
        return Err(Abstain::Incomplete);
    }
    if f.completion == Completion::Conflict ||
        (p.method == Method::Pc && edges.iter().any(|e| e.is_bidirected()))
    {
        return Err(Abstain::Conflict);
    }
    if ambiguous {
        return Err(Abstain::Ambiguous);
    }
    if p.background {
        return Err(Abstain::Restricted);
    }
    let family = match p.method {
        Method::Pc => Family::Cpdag,
        Method::Fci => Family::Pag,
        Method::Rfci => return Err(Abstain::Rfci),
    };
    let graph = CandidateGraph::new(
        p.study,
        p.output,
        family,
        p.variables.clone(),
        edges.to_vec(),
        p.limits,
    )
    .and_then(CandidateGraph::validate)
    .map_err(|e| match e {
        GraphError::Budget => Abstain::Budget,
        _ => Abstain::NonCanonical,
    })?;
    verify_separators(&graph, f.separators.as_deref().unwrap_or_default())?;
    Ok(graph)
}

/// Decode worker marks, preserve all observations and independently check
/// unrestricted completed structural proposals. Receipt contents remain
/// worker attestations. No claim follows about empirical CI validity.
/// # Errors
/// Rejects incompatible bindings, unsupported designs, unusable executions,
/// excessive inputs and malformed matrices or evidence.
pub fn import<'a>(
    expected: &Profile,
    frame: &'a Frame<'a>,
) -> Result<Report<'a>, Error> {
    bind(expected, frame)?;
    let edges = decode(expected, frame)?;
    cross_check(frame, &edges)?;
    let ambiguous = witnesses(frame, &edges)?;
    let class = check_class(frame, &edges, ambiguous);
    Ok(Report {
        frame,
        edges,
        class,
    })
}

fn verify_separators(
    graph: &CheckedGraph,
    reported: &[Separator],
) -> Result<(), Abstain> {
    for s in reported {
        match graph.signature_separated(s.x, s.y, &s.given) {
            Ok(true) => {},
            Ok(false) => return Err(Abstain::Conflict),
            Err(GraphError::Budget) => return Err(Abstain::Budget),
            Err(_) => return Err(Abstain::NonCanonical),
        }
    }
    Ok(())
}
