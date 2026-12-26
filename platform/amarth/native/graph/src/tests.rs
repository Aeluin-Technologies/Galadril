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

fn nodes<const N: usize>() -> Result<[(VariableId, Role); N], GraphError> {
    let s = study()?;
    let mut ids = [(VariableId::new(s, 1)?, Role::Observed); N];
    for (index, entry) in (1u64..).zip(&mut ids) {
        entry.0 = VariableId::new(s, index)?;
    }
    Ok(ids)
}

#[test]
fn ancestral_checks_are_distinct_from_id() -> Result<(), GraphError> {
    let ids = nodes::<4>()?;
    let [(x, _), (a, _), (b, _), (y, _)] = ids;
    let p = study()?.revision();
    let cycle = vec![
        Edge::directed(a, b, p)?,
        Edge::directed(b, x, p)?,
        Edge::bidirected(x, a, p)?,
    ];
    graph(Family::Admg, &ids, cycle.clone())?.validate()?;
    assert_eq!(
        graph(Family::Mag, &ids, cycle)?.validate(),
        Err(GraphError::Incompatible)
    );
    let incidence = vec![
        Edge::new(x, Mark::Tail, a, Mark::Tail, p)?,
        Edge::directed(b, a, p)?,
    ];
    assert_eq!(
        graph(Family::Mag, &ids, incidence)?.validate(),
        Err(GraphError::Incompatible)
    );
    let inducing = vec![
        Edge::bidirected(x, a, p)?,
        Edge::bidirected(a, b, p)?,
        Edge::bidirected(b, y, p)?,
        Edge::directed(a, y, p)?,
        Edge::directed(b, x, p)?,
    ];
    assert_eq!(
        graph(Family::Mag, &ids, inducing)?.validate(),
        Err(GraphError::NotCanonical)
    );
    Ok(())
}

#[test]
fn collider_and_descendant_open_the_path() -> Result<(), GraphError> {
    let ids = nodes::<4>()?;
    let [(x, _), (a, _), (b, _), (y, _)] = ids;
    let p = study()?.revision();
    let edges = vec![
        Edge::directed(x, a, p)?,
        Edge::directed(y, a, p)?,
        Edge::directed(a, b, p)?,
    ];
    for family in [Family::Dag, Family::Mag, Family::Admg] {
        let checked = graph(family, &ids, edges.clone())?.validate()?;
        assert!(checked.separated(x, y, &[])?);
        assert!(!checked.separated(y, x, &[b])?);
        assert!(!checked.separated(x, y, &[a])?);
        assert!(checked.separated(x, y, &[x]).is_err());
    }
    Ok(())
}

#[test]
fn three_vertex_chain_classes_match_the_collider_oracle()
-> Result<(), GraphError> {
    let ids = nodes::<3>()?;
    let [(a, _), (b, _), (c, _)] = ids;
    let p = study()?.revision();
    use Mark::{Circle, Head, Tail};
    let marks = [Tail, Head, Circle];
    for (x, y, z) in [
        (a, b, c),
        (b, a, c),
        (a, c, b),
        (c, b, a),
        (c, a, b),
        (b, c, a),
    ] {
        for family in [Family::Pag, Family::Cpdag] {
            let outer = if family == Family::Pag { Circle } else { Tail };
            for mut code in 0..81 {
                let [l, m, n, r] = [(); 4]
                    .map(|()| {
                        let index = code % 3;
                        code /= 3;
                        marks.get(index).copied()
                    })
                    .map(|opt| opt.ok_or(GraphError::InvalidValue));
                let (l, m, n, r) = (l?, m?, n?, r?);
                let edges =
                    vec![Edge::new(x, l, y, m, p)?, Edge::new(y, n, z, r, p)?];
                let result = graph(family, &ids, edges)?.validate();
                let valid = l == outer &&
                    r == outer &&
                    m == n &&
                    (m == Head || m == outer);
                if valid {
                    assert_eq!(
                        result?.receipt().signature().map(<[bool]>::len),
                        Some(6)
                    );
                } else {
                    assert_eq!(result, Err(GraphError::NotCanonical))
                }
            }
        }
    }
    Ok(())
}

#[test]
fn exhaustion_and_foreign_handles_fail_closed() -> Result<(), GraphError> {
    let s = study()?;
    let [(x, _), (y, _)] = nodes::<2>()?;
    let foreign = Scope::new(1, 2, 7, 4)?;
    assert_eq!(
        Edge::directed(x, y, Revision::new(foreign, 1, 1)?),
        Err(GraphError::ScopeMismatch)
    );
    let cut = Study::new(s.revision(), Revision::new(s.scope(), 2, 2)?)?;
    assert_eq!(
        Edge::directed(x, VariableId::new(cut, 2)?, s.revision()),
        Err(GraphError::ScopeMismatch)
    );
    let limits = Limits {
        work: 0,
        ..Limits::default()
    };
    for family in [Family::Pag, Family::Cpdag, Family::Mag, Family::Dag] {
        let pair = pair(family, Mark::Tail, Mark::Head)?;
        let result = CandidateGraph::new(
            s,
            pair.revision(),
            family,
            pair.variables().to_vec(),
            pair.edges().to_vec(),
            limits,
        )?
        .validate();
        if family == Family::Dag {
            assert_eq!(result?.separated(x, y, &[]), Err(GraphError::Budget));
        } else {
            assert_eq!(result, Err(GraphError::Budget))
        }
    }
    Ok(())
}

#[test]
fn dynamic_model_retains_every_lag_and_needs_history() -> Result<(), GraphError>
{
    let s = study()?;
    let x = VariableId::new(s, 1)?;
    let v = Variable::new(x, Domain::Real, Role::Observed)?;
    let model = DynamicScm::new(
        s,
        vec![Transition {
            target: v,
            kernel: s.revision(),
            parents: vec![(x, 1), (x, 2)],
        }],
        s.projection(),
        Limits::default(),
    )?;
    let revision = Revision::new(s.scope(), 4, 1)?;
    assert_eq!(
        model.unroll(revision, 2, &[x.at(-1)]),
        Err(GraphError::Chronology)
    );
    let checked = model.unroll(revision, 2, &[x.at(-1), x.at(-2)])?;
    assert_eq!(checked.edges().len(), 4);
    assert_eq!(checked.variables().len(), 4);
    assert_eq!(
        checked
            .edges()
            .iter()
            .filter(|e| e.lag() == Some(2))
            .count(),
        2
    );
    Ok(())
}

#[test]
fn exact_contraction_is_stable_under_clamping() -> Result<(), GraphError> {
    let s = study()?;
    let x =
        Variable::new(VariableId::new(s, 1)?, Domain::Real, Role::Observed)?;
    let y =
        Variable::new(VariableId::new(s, 2)?, Domain::Real, Role::Observed)?;
    let mut system = vec![
        Equation {
            target: x,
            offset: 1,
            coefficients: vec![(y.id(), -3)],
        },
        Equation {
            target: y,
            offset: 2,
            coefficients: vec![(x.id(), 1)],
        },
    ];
    assert_eq!(
        LinearBlock::certify(
            s,
            s.revision(),
            system.clone(),
            3,
            Limits::default()
        ),
        Err(GraphError::Incompatible)
    );
    let block = LinearBlock::certify(
        s,
        s.revision(),
        std::mem::take(&mut system),
        4,
        Limits::default(),
    )?;
    let result = block.verify(&[(x.id(), 4), (y.id(), 3)], &[(x.id(), 4)])?;
    assert_eq!(result.error_bound(), (0, 1));
    assert_eq!(block.contraction(), (3, 4));
    assert_eq!(
        block
            .verify(&[(x.id(), 4), (y.id(), 2)], &[(x.id(), 4)])?
            .error_bound(),
        (4, 1)
    );
    assert_eq!(
        block.verify(&[(x.id(), 3), (y.id(), 3)], &[(x.id(), 4)]),
        Err(GraphError::InvalidValue)
    );
    Ok(())
}

#[test]
fn shared_relational_sources_remain_one_ground_coordinate()
-> Result<(), GraphError> {
    let s = study()?;
    let pin = |key| Revision::new(s.scope(), key, 1);
    let variable = |key| {
        Variable::new(VariableId::new(s, key)?, Domain::Real, Role::Observed)
    };
    let terminal = variable(10)?;
    let base = variable(20)?;
    let other = variable(30)?;
    let rule = RelationalRule {
        schema: pin(3)?,
        dependency: pin(4)?,
        terminal: Domain::Real,
        base: Domain::Real,
        terminal_cardinality: Cardinality::Many,
        base_cardinality: Cardinality::One,
    };
    let members = vec![
        Member::Terminal(pin(5)?, terminal),
        Member::Base(pin(6)?, base),
        Member::Base(pin(7)?, other),
    ];
    let links = vec![
        Relationship {
            occurrence: pin(8)?,
            terminal: pin(5)?,
            base: pin(6)?,
        },
        Relationship {
            occurrence: pin(9)?,
            terminal: pin(5)?,
            base: pin(7)?,
        },
    ];
    let skeleton = Skeleton {
        revision: pin(10)?,
        members,
        links,
    };
    let checked = rule.ground(s, pin(11)?, &skeleton, Limits::default())?;
    assert_eq!(checked.graph().variables().len(), 3);
    assert_eq!(checked.graph().edges().len(), 2);
    assert_eq!(checked.support(terminal.id(), base.id()), Some(pin(8)?));
    let restricted = RelationalRule {
        terminal_cardinality: Cardinality::One,
        ..rule
    };
    assert_eq!(
        restricted.ground(s, pin(11)?, &skeleton, Limits::default()),
        Err(GraphError::Conflict)
    );
    Ok(())
}

#[test]
fn verify_complete_order_and_reject_wrong_edges() -> Result<(), GraphError> {
    let forward = pair(Family::Dag, Mark::Tail, Mark::Head)?;
    let reverse = pair(Family::Dag, Mark::Head, Mark::Tail)?;
    let [(x, _), (y, _)] = nodes::<2>()?;
    let checked = forward.clone().validate()?;
    checked.verify(&forward)?;
    assert_eq!(checked.verify(&reverse), Err(GraphError::Conflict));
    assert_eq!(forward.verify_order(&[x, x]), Err(GraphError::Conflict));
    assert_eq!(forward.verify_order(&[x]), Err(GraphError::Conflict));
    assert_eq!(forward.verify_order(&[y, x]), Err(GraphError::Cycle));
    Ok(())
}

#[test]
fn candidate_validation_rejects_mirrored_conflict_and_invalid_manifests()
-> Result<(), GraphError> {
    let s = study()?;
    let ids = nodes::<2>()?;
    let [(a, _), (b, _)] = ids;
    let p = s.revision();
    let arrow = Edge::directed(a, b, p)?;
    let mirrored = Edge::new(b, Mark::Head, a, Mark::Tail, p)?;
    assert_eq!(arrow, mirrored);
    for other in [mirrored, Edge::directed(b, a, p)?] {
        assert_eq!(
            graph(Family::Admg, &ids, vec![arrow, other])?.validate(),
            Err(GraphError::Conflict)
        );
    }
    assert_eq!(
        graph(Family::Dag, &[(a, Role::Observed)], vec![arrow]),
        Err(GraphError::UnknownVertex)
    );
    assert_eq!(
        graph(
            Family::Dag,
            &[(a, Role::Observed), (a, Role::Hidden)],
            vec![]
        ),
        Err(GraphError::DuplicateVertex)
    );
    assert_eq!(Edge::directed(a, a, p), Err(GraphError::SelfEdge));
    assert_eq!(
        Variable::new(a, Domain::Real, Role::Mask),
        Err(GraphError::InvalidValue)
    );
    assert_eq!(
        Variable::new(a, Domain::Vector(0), Role::Hidden),
        Err(GraphError::InvalidValue)
    );
    assert_eq!(VariableId::new(s, 0), Err(GraphError::InvalidValue));
    assert_eq!(Scope::new(0, 1, 1, 1), Err(GraphError::InvalidValue));
    assert_eq!(
        Revision::new(s.scope(), 1, 0),
        Err(GraphError::InvalidValue)
    );
    Ok(())
}

#[test]
fn alternative_bow_branches_matter_when_conditioned() -> Result<(), GraphError>
{
    let ids = nodes::<3>()?;
    let [(a, _), (b, _), (c, _)] = ids;
    let p = study()?.revision();
    let edges = vec![
        Edge::directed(b, a, p)?,
        Edge::bidirected(a, b, p)?,
        Edge::directed(c, b, p)?,
    ];
    let checked = graph(Family::Admg, &ids, edges)?.validate()?;
    let open = checked.connecting_path(a, c, &[])?;
    let conditioned = checked.connecting_path(a, c, &[b])?;
    assert!(open.is_some() && conditioned.is_some());
    assert_ne!(open, conditioned);
    Ok(())
}

mod signature;
