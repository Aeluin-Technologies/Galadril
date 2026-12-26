//! Acceptance vectors for the graph profile.
use super::*;

fn study() -> Result<Study, GraphError> {
    let scope = Scope::new(1, 2, 3, 4)?;
    Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)
}

fn pair(
    family: Family,
    left: Mark,
    right: Mark,
) -> Result<CandidateGraph, GraphError> {
    let s = study()?;
    let a = VariableId::new(s, 1)?;
    let b = VariableId::new(s, 2)?;
    let edges = vec![Edge::new(a, left, b, right, s.revision())?];
    let variables = vec![
        Variable::new(a, Domain::Binary, Role::Observed)?,
        Variable::new(b, Domain::Binary, Role::Observed)?,
    ];
    CandidateGraph::new(
        s,
        Revision::new(s.scope(), 3, 1)?,
        family,
        variables,
        edges,
        Limits::default(),
    )
}

#[test]
fn extension_does_not_certify_an_unrestricted_pag() -> Result<(), GraphError> {
    let proposed = pair(Family::Pag, Mark::Tail, Mark::Head)?;
    assert_eq!(proposed.validate(), Err(GraphError::NotCanonical));
    pair(Family::Pag, Mark::Circle, Mark::Circle)?.validate()?;
    Ok(())
}

fn graph(
    family: Family,
    ids: &[(VariableId, Role)],
    edges: Vec<Edge>,
) -> Result<CandidateGraph, GraphError> {
    let s = study()?;
    let variables = ids
        .iter()
        .map(|&(id, role)| Variable::new(id, Domain::Binary, role))
        .collect::<Result<_, _>>()?;
    CandidateGraph::new(
        s,
        Revision::new(s.scope(), 3, 1)?,
        family,
        variables,
        edges,
        Limits::default(),
    )
}

#[test]
fn bows_retain_direction_and_isolates() -> Result<(), GraphError> {
    let s = study()?;
    let p = s.revision();
    let a = VariableId::new(s, 1)?;
    let b = VariableId::new(s, 2)?;
    let c = VariableId::new(s, 3)?;
    let ids = [
        (a, Role::Observed),
        (c, Role::Observed),
        (b, Role::Observed),
    ];
    let edges = vec![Edge::directed(b, a, p)?, Edge::bidirected(a, b, p)?];
    let checked = graph(Family::Admg, &ids, edges.clone())?.validate()?;
    assert_eq!(checked.edges().len(), 2);
    assert_eq!(checked.topological_order(), Some([b, c, a].as_slice()));
    assert_eq!(
        graph(Family::Dag, &ids, edges)?.validate(),
        Err(GraphError::Conflict)
    );
    let cycle = vec![
        Edge::directed(a, b, p)?,
        Edge::directed(b, c, p)?,
        Edge::directed(c, a, p)?,
    ];
    assert_eq!(
        graph(Family::Dag, &ids, cycle)?.validate(),
        Err(GraphError::Cycle)
    );
    Ok(())
}

#[test]
fn inclusion_and_hidden_future_are_explicit() -> Result<(), GraphError> {
    let s = study()?;
    let p = s.revision();
    let a = VariableId::new(s, 1)?.at(5);
    let b = VariableId::new(s, 2)?.at(6);
    let c = VariableId::new(s, 3)?.at(2);
    let ids = [(a, Role::Observed), (b, Role::Hidden), (c, Role::Observed)];
    let edges = vec![Edge::directed(a, b, p)?, Edge::directed(b, c, p)?];
    assert_eq!(
        graph(Family::Dag, &ids, edges)?.validate(),
        Err(GraphError::Chronology)
    );
    assert_eq!(
        graph(Family::Admg, &[(a, Role::Selection)], vec![])?.validate(),
        Err(GraphError::Incompatible)
    );
    Ok(())
}
