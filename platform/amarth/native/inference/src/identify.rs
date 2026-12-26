//! Construct truncated factorizations or nested fixing certificates.
use super::*;

#[derive(Clone, Copy)]
pub(super) enum Path {
    Parents,
    Children,
    Spouses,
}

pub(super) fn reach(
    graph: &CheckedGraph,
    active: &Set,
    seeds: &Set,
    path: Path,
) -> Set {
    let mut reached = seeds.clone();
    let mut stack: Vec<_> = seeds.iter().copied().collect();
    while let Some(node) = stack.pop() {
        for edge in graph.edges() {
            let next = match path {
                Path::Parents => edge
                    .direction()
                    .filter(|&(_, v)| v == node)
                    .map(|(u, _)| u),
                Path::Children => edge
                    .direction()
                    .filter(|&(u, _)| u == node)
                    .map(|(_, v)| v),
                Path::Spouses
                    if edge.is_bidirected() && edge.left() == node =>
                {
                    Some(edge.right())
                },
                Path::Spouses
                    if edge.is_bidirected() && edge.right() == node =>
                {
                    Some(edge.left())
                },
                Path::Spouses => None,
            };
            if let Some(v) = next
                && active.contains(&v)
                && reached.insert(v)
            {
                stack.push(v);
            }
        }
    }
    reached
}

fn next_step(
    graph: &CheckedGraph,
    random: &Set,
    district: &Set,
) -> Option<Fix> {
    for &node in random.difference(district) {
        let start = Set::from([node]);
        let descendants = reach(graph, random, &start, Path::Children);
        let partners = reach(graph, random, &start, Path::Spouses);
        if descendants.intersection(&partners).count() == 1 {
            return Some(Fix {
                node,
                given: random - &descendants,
            });
        }
    }
    None
}

fn mixed(q: &Query<'_>, vertices: &Set) -> Expression {
    let remaining = vertices - &q.interventions.keys().copied().collect();
    let ancestors = reach(q.graph, &remaining, &q.outcomes, Path::Parents);
    let mut todo = ancestors.clone();
    let mut blocks = Vec::new();
    while let Some(&seed) = todo.first() {
        let district =
            reach(q.graph, &ancestors, &Set::from([seed]), Path::Spouses);
        todo = &todo - &district;
        let mut random = vertices.clone();
        let mut block = Block {
            district,
            steps: Vec::new(),
        };
        while random != block.district {
            let Some(step) = next_step(q.graph, &random, &block.district)
            else {
                return Expression::Stuck {
                    ancestors,
                    block,
                    residual: random,
                };
            };
            random.remove(&step.node);
            block.steps.push(step);
        }
        blocks.push(block);
    }
    Expression::Product { ancestors, blocks }
}

/// Derive a marginal intervention proof under the premises of [Query].
/// # Errors
/// Rejects invalid targets and unsupported profiles. More than sixteen
/// variables exceeds this bounded proof profile.
pub fn identify<'g>(q: &Query<'g>) -> Result<Proof<'g>, Error> {
    let vertices = q.validate()?;
    let expression = if q.graph.family() == Family::Dag {
        let mut factors: BTreeMap<_, _> = vertices
            .iter()
            .filter(|v| !q.interventions.contains_key(v))
            .map(|&v| (v, Set::new()))
            .collect();
        for edge in q.graph.edges() {
            let (a, b) = edge.direction().ok_or(Error::Unsupported)?;
            if let Some(parents) = factors.get_mut(&b) {
                parents.insert(a);
            }
        }
        Expression::Dag(factors)
    } else {
        mixed(q, &vertices)
    };
    Ok(Proof {
        query: q.clone(),
        expression,
    })
}
