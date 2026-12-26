//! Independent endpoint vectors and finite adversarial permutations.
use amarth_graph::{Domain, GraphError, Mark, Role, Scope};

use super::*;

type Test = Result<(), Box<dyn std::error::Error>>;

fn profile() -> Result<Profile, GraphError> {
    let s = Scope::new(1, 2, 3, 4)?;
    let study = Study::new(Revision::new(s, 1, 1)?, Revision::new(s, 2, 1)?)?;
    Ok(Profile {
        study,
        protocol: Revision::new(s, 3, 1)?,
        output: Revision::new(s, 4, 1)?,
        variables: (1..=4)
            .map(|key| {
                Variable::new(
                    VariableId::new(study, key)?,
                    Domain::Real,
                    Role::Observed,
                )
            })
            .collect::<Result<_, _>>()?,
        method: Method::Fci,
        depth: None,
        path: None,
        selection: Selection::Absent,
        background: false,
        premises: Premises {
            markov: Some(true),
            faithful: Some(true),
            acyclic: Some(true),
            independent_units: Some(true),
            valid_ci: Some(true),
            sufficient: None,
        },
        limits: Limits::default(),
    })
}

fn oracle(p: &Profile) -> Result<Frame<'static>, GraphError> {
    let id = |k| VariableId::new(p.study, k);
    let list = vec![
        (
            Edge::new(id(1)?, Mark::Circle, id(2)?, Mark::Head, p.protocol)?,
            None,
        ),
        (
            Edge::new(id(3)?, Mark::Circle, id(2)?, Mark::Head, p.protocol)?,
            None,
        ),
        (
            Edge::directed(id(2)?, id(4)?, p.protocol)?,
            Some(Colors {
                directness: Directness::Dd,
                latent: Latent::Nl,
            }),
        ),
    ];
    Ok(Frame {
        profile: p.clone(),
        version: "0.1.4.8",
        entry: "fci",
        completion: Completion::Complete,
        matrix: vec![
            vec![0, 2, 0, 0],
            vec![1, 0, 1, -1],
            vec![0, 2, 0, 0],
            vec![0, 1, 0, 0],
        ],
        edge_list: Some(list),
        ambiguous: vec![],
        separators: None,
    })
}

#[test]
fn actual_fci_matrix_matches_edge_list_and_whole_pag_after_every_permutation()
-> Test {
    let p = profile()?;
    let frame = oracle(&p)?;
    let baseline = import(&p, &frame)?;
    let checked = baseline.checked().map_err(|_| Error::Evidence)?;
    assert_eq!(checked.family(), Family::Pag);
    assert_eq!(checked.edges().len(), 3);
    assert_eq!(baseline.frame(), &frame);
    let mut cases = 0;
    for i in 0..4 {
        for j in 0..4 {
            for k in 0..4 {
                for l in 0..4 {
                    let order = [i, j, k, l];
                    if order
                        .into_iter()
                        .collect::<std::collections::BTreeSet<_>>()
                        .len() !=
                        4
                    {
                        continue;
                    }
                    let mut permuted = frame.clone();
                    permuted.profile.variables = order
                        .iter()
                        .map(|&a| {
                            p.variables.get(a).copied().ok_or(Error::Layout)
                        })
                        .collect::<Result<_, _>>()?;
                    permuted.matrix = order
                        .iter()
                        .map(|&a| {
                            order
                                .iter()
                                .map(|&b| {
                                    frame
                                        .matrix
                                        .get(a)
                                        .and_then(|row| row.get(b))
                                        .copied()
                                        .ok_or(Error::Layout)
                                })
                                .collect()
                        })
                        .collect::<Result<_, _>>()?;
                    let actual = import(&permuted.profile, &permuted)?;
                    assert_eq!(actual.checked(), Ok(checked));
                    cases += 1;
                }
            }
        }
    }
    assert_eq!(cases, 24);
    Ok(())
}

#[test]
fn published_rfci_reference_is_column_coded_and_never_promoted_to_fci() -> Test
{
    let mut p = profile()?;
    p.method = Method::Rfci;
    let mut f = oracle(&p)?;
    f.version = "2.7-11";
    f.entry = "rfci";
    f.matrix = vec![
        vec![0, 1, 1, 0],
        vec![1, 0, 0, 2],
        vec![1, 0, 0, 2],
        vec![0, 3, 3, 0],
    ];
    f.edge_list = None;
    let result = import(&p, &f)?;
    let arrows: Vec<_> = result
        .edges()
        .iter()
        .filter_map(|e| e.direction())
        .map(|(x, y)| (x.key(), y.key()))
        .collect();
    assert_eq!(arrows, [(2, 4), (3, 4)]);
    assert_eq!(result.checked(), Err(Abstain::Rfci));
    Ok(())
}

#[test]
fn actual_pc_oracle_preserves_repeat_separators_and_refuses_contradictions()
-> Test {
    let mut p = profile()?;
    p.method = Method::Pc;
    p.premises.sufficient = Some(true);
    let mut f = oracle(&p)?;
    f.entry = "pc";
    f.edge_list = None;
    f.matrix = vec![
        vec![0, -1, 0, 0],
        vec![1, 0, 1, -1],
        vec![0, -1, 0, 0],
        vec![0, 1, 0, 0],
    ];
    let id = |k| VariableId::new(p.study, k);
    let mut log = Vec::new();
    for (x, y) in [(1, 3), (1, 4), (3, 1), (3, 4), (4, 1), (4, 3)] {
        for _ in 0..2 {
            log.push(Separator {
                x: id(x)?,
                y: id(y)?,
                given: if x == 4 || y == 4 {
                    vec![id(2)?]
                } else {
                    vec![]
                },
            });
        }
    }
    f.separators = Some(log);
    let result = import(&p, &f)?;
    assert_eq!(
        result.checked().map_err(|_| Error::Evidence)?.family(),
        Family::Cpdag
    );
    assert_eq!(result.frame().separators.as_ref().map(Vec::len), Some(12));
    let contrary = Separator {
        x: id(1)?,
        y: id(3)?,
        given: vec![id(2)?],
    };
    f.separators
        .as_mut()
        .ok_or(Error::Evidence)?
        .push(contrary.clone());
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::Ambiguous));
    f.separators = Some(vec![contrary]);
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::Conflict));
    Ok(())
}

#[test]
fn reject_unknown_assumptions_changed_bindings_and_malformed_matrices() -> Test
{
    let p = profile()?;
    let mut f = oracle(&p)?;
    f.entry = "rfci";
    assert!(matches!(import(&p, &f), Err(Error::Binding)));
    let mut f = oracle(&p)?;
    f.profile.protocol = Revision::new(p.study.scope(), 3, 2)?;
    assert!(matches!(import(&p, &f), Err(Error::Binding)));
    let mut unknown = p.clone();
    unknown.premises.valid_ci = None;
    assert!(matches!(
        import(&unknown, &oracle(&unknown)?),
        Err(Error::Design)
    ));
    unknown = p.clone();
    unknown.selection = Selection::Unknown;
    assert!(matches!(
        import(&unknown, &oracle(&unknown)?),
        Err(Error::Design)
    ));
    let mut f = oracle(&p)?;
    f.matrix.pop();
    assert!(matches!(import(&p, &f), Err(Error::Layout)));
    for code in i8::MIN..=i8::MAX {
        let mut f = oracle(&p)?;
        *f.matrix
            .first_mut()
            .and_then(|row| row.get_mut(1))
            .ok_or(Error::Layout)? = code;
        assert_eq!(import(&p, &f).is_ok(), code == 2);
    }
    let mut f = oracle(&p)?;
    f.matrix = vec![
        vec![0, 1, 0, 0],
        vec![2, 0, 2, 1],
        vec![0, 1, 0, 0],
        vec![0, -1, 0, 0],
    ];
    assert!(matches!(import(&p, &f), Err(Error::Evidence)));
    Ok(())
}

#[test]
fn abstention_preserves_raw_frame_without_licensing_another_method() -> Test {
    let p = profile()?;
    let mut f = oracle(&p)?;
    f.completion = Completion::Failed;
    assert!(matches!(import(&p, &f), Err(Error::Worker)));
    f.completion = Completion::NoEvidence;
    assert!(matches!(import(&p, &f), Err(Error::NoEvidence)));
    f.completion = Completion::Conflict;
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::Conflict));
    f.completion = Completion::Truncated;
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::Incomplete));
    f.completion = Completion::Complete;
    f.profile.depth = Some(0);
    let result = import(&f.profile, &f)?;
    assert_eq!(result.checked(), Err(Abstain::Incomplete));
    assert_eq!(result.frame().profile.method, Method::Fci);
    f.profile.depth = None;
    f.profile.path = Some(2);
    assert_eq!(import(&f.profile, &f)?.checked(), Err(Abstain::Incomplete));
    f.profile.path = None;
    f.profile.background = true;
    assert_eq!(import(&f.profile, &f)?.checked(), Err(Abstain::Restricted));
    f.profile.background = false;
    f.profile.limits.work = 1;
    assert_eq!(import(&f.profile, &f)?.checked(), Err(Abstain::Budget));
    f.profile = p.clone();
    let id = |k| VariableId::new(p.study, k);
    f.ambiguous.push((id(1)?, id(2)?, id(3)?));
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::Ambiguous));
    f.ambiguous.push((id(1)?, id(2)?, id(7)?));
    assert!(matches!(import(&p, &f), Err(Error::Evidence)));
    Ok(())
}

#[test]
fn noncanonical_two_variable_pag_is_only_an_unchecked_import() -> Test {
    let mut p = profile()?;
    p.variables.truncate(2);
    let mut f = oracle(&p)?;
    f.matrix = vec![vec![0, -1], vec![1, 0]];
    let edge = Edge::directed(
        VariableId::new(p.study, 1)?,
        VariableId::new(p.study, 2)?,
        p.protocol,
    )?;
    f.edge_list = Some(vec![(
        edge,
        Some(Colors {
            directness: Directness::Dd,
            latent: Latent::Pl,
        }),
    )]);
    assert_eq!(import(&p, &f)?.checked(), Err(Abstain::NonCanonical));
    Ok(())
}

#[test]
fn actual_hidden_parent_oracle_retains_circles_without_sufficiency() -> Test {
    let p = profile()?;
    let mut f = oracle(&p)?;
    f.matrix = vec![
        vec![0, 2, 2, 0],
        vec![2, 0, 2, 0],
        vec![2, 2, 0, 2],
        vec![0, 0, 2, 0],
    ];
    let mut list = Vec::new();
    for (a, b) in [(1, 2), (1, 3), (2, 3), (3, 4)] {
        let edge = Edge::new(
            VariableId::new(p.study, a)?,
            Mark::Circle,
            VariableId::new(p.study, b)?,
            Mark::Circle,
            p.protocol,
        )?;
        list.push((edge, None));
    }
    f.edge_list = Some(list);
    let result = import(&p, &f)?;
    assert_eq!(
        result.checked().map_err(|_| Error::Evidence)?.family(),
        Family::Pag
    );
    assert!(
        result
            .edges()
            .iter()
            .all(|e| e.at_left() == Mark::Circle &&
                e.at_right() == Mark::Circle)
    );
    let mut pc = p;
    pc.method = Method::Pc;
    f.profile = pc.clone();
    f.entry = "pc";
    assert!(matches!(import(&pc, &f), Err(Error::Design)));
    Ok(())
}
