//! Independent endpoint vectors and finite adversarial permutations.
use super::*;
use amarth_graph::{Domain, GraphError, Mark, Role, Scope};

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
                        .len()
                        != 4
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
