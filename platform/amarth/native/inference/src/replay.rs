//! Check certificates against D1's immutable validated graph. Replay uses
//! topological propagation and edge closure without calling the search.
use super::*;

fn require(condition: bool) -> Result<(), Error> {
    condition.then_some(()).ok_or(Error::InvalidProof)
}

fn district(graph: &CheckedGraph, active: &Set, node: VariableId) -> Set {
    let mut members = Set::from([node]);
    loop {
        let before = members.len();
        for edge in graph.edges().iter().filter(|e| e.is_bidirected()) {
            let (a, b) = (edge.left(), edge.right());
            if active.contains(&a)
                && active.contains(&b)
                && (members.contains(&a) || members.contains(&b))
            {
                members.extend([a, b]);
            }
        }
        if members.len() == before {
            return members;
        }
    }
}

fn descendants(
    graph: &CheckedGraph,
    random: &Set,
    node: VariableId,
) -> Result<Set, Error> {
    let mut seen = Set::from([node]);
    for &source in graph.topological_order().ok_or(Error::InvalidProof)? {
        if seen.contains(&source) {
            for (u, v) in graph.edges().iter().filter_map(|e| e.direction()) {
                if source == u && random.contains(&v) {
                    seen.insert(v);
                }
            }
        }
    }
    Ok(seen)
}

fn check_ancestors(q: &Query<'_>, claimed: &Set) -> Result<(), Error> {
    require(q.graph.family() == Family::Admg)?;
    let mut actual = q.outcomes.clone();
    for &node in q
        .graph
        .topological_order()
        .ok_or(Error::InvalidProof)?
        .iter()
        .rev()
    {
        if actual.contains(&node) {
            for (parent, child) in
                q.graph.edges().iter().filter_map(|e| e.direction())
            {
                if node == child && !q.interventions.contains_key(&parent) {
                    actual.insert(parent);
                }
            }
        }
    }
    require(&actual == claimed)
}

fn replay(
    graph: &CheckedGraph,
    vertices: &Set,
    ancestors: &Set,
    block: &Block,
) -> Result<Set, Error> {
    let &seed = block.district.first().ok_or(Error::InvalidProof)?;
    require(
        ancestors.contains(&seed)
            && district(graph, ancestors, seed) == block.district,
    )?;
    let mut random = vertices.clone();
    for fix in &block.steps {
        require(
            random.contains(&fix.node) && !block.district.contains(&fix.node),
        )?;
        let below = descendants(graph, &random, fix.node)?;
        require(fix.given == &random - &below)?;
        let peers = district(graph, &random, fix.node);
        require(below.intersection(&peers).all(|&v| v == fix.node))?;
        random.remove(&fix.node);
    }
    Ok(random)
}

fn check_dag(
    q: &Query<'_>,
    vertices: &Set,
    factors: &BTreeMap<VariableId, Set>,
) -> Result<(), Error> {
    require(q.graph.family() == Family::Dag)?;
    require(factors.len() + q.interventions.len() == vertices.len())?;
    for (node, parents) in factors {
        require(
            vertices.contains(node) && !q.interventions.contains_key(node),
        )?;
        let expected: Set = q
            .graph
            .edges()
            .iter()
            .filter_map(|e| e.direction())
            .filter_map(|(u, v)| (&v == node).then_some(u))
            .collect();
        require(&expected == parents)?;
    }
    Ok(())
}

/// Replay the exact target, graph, premises, elimination binders, denominator
/// scopes and complete district coverage or stuck residual independently.
/// # Errors
/// Returns a request error for an inadmissible profile or [Error::InvalidProof]
/// on any divergence, including replay against a distinct projection.
pub fn verify<'p, 'g>(
    q: &Query<'g>,
    proof: &'p Proof<'g>,
) -> Result<Verified<'p, 'g>, Error> {
    let vertices = q.validate()?;
    require(q == &proof.query)?;
    match &proof.expression {
        Expression::Dag(factors) => check_dag(q, &vertices, factors)?,
        Expression::Product { ancestors, blocks } => {
            check_ancestors(q, ancestors)?;
            let mut covered = Set::new();
            for block in blocks {
                require(covered.is_disjoint(&block.district))?;
                require(
                    replay(q.graph, &vertices, ancestors, block)?
                        == block.district,
                )?;
                covered.extend(&block.district);
            }
            require(&covered == ancestors)?;
        },
        Expression::Stuck {
            ancestors,
            block,
            residual,
        } => {
            check_ancestors(q, ancestors)?;
            require(
                &replay(q.graph, &vertices, ancestors, block)? == residual,
            )?;
            require(residual != &block.district)?;
            for &node in residual.difference(&block.district) {
                let peers = district(q.graph, residual, node);
                require(
                    descendants(q.graph, residual, node)?
                        .intersection(&peers)
                        .any(|&v| v != node),
                )?;
            }
            return Ok(Verified::Obstruction(Obstruction {
                district: &block.district,
                residual,
            }));
        },
    }
    Ok(Verified::Functional(Functional(proof)))
}
