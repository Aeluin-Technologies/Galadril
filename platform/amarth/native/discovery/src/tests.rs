//! Analytic d-separation oracles, independent of the discovery implementation.
use super::*;
use amarth_graph::{Domain, GraphError, Role, Scope};
use amarth_graph::{Revision, Study, Variable, VariableId};

type Test = Result<(), Box<dyn std::error::Error>>;

fn study() -> Result<Study, GraphError> {
    let scope = Scope::new(1, 2, 3, 4)?;
    Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)
}

fn request(keys: &[u64]) -> Result<Request, GraphError> {
    let s = study()?;
    Ok(Request {
        study: s,
        protocol: Revision::new(s.scope(), 3, 1)?,
        output: Revision::new(s.scope(), 4, 1)?,
        variables: keys
            .iter()
            .map(|&k| {
                Variable::new(
                    VariableId::new(s, k)?,
                    Domain::Binary,
                    Role::Observed,
                )
            })
            .collect::<Result<_, _>>()?,
        premises: Premises {
            markov: Some(true),
            acyclic: Some(true),
            faithful: Some(true),
            sufficient: Some(true),
            independent_units: Some(true),
            selection_free: Some(true),
            valid_ci: Some(true),
        },
        budget: Budget {
            tests: 1000,
            depth: 5,
            steps: 100_000,
        },
    })
}

struct Oracle(fn(u64, u64, &[u64]) -> bool);
impl Evidence for Oracle {
    fn check(&self, _: &Request) -> Result<(), Stop> {
        Ok(())
    }
    fn test(&mut self, query: &Query) -> Result<Decision, Stop> {
        let given: Vec<_> = query.given.iter().map(|id| id.key()).collect();
        Ok(if (self.0)(query.left.key(), query.right.key(), &given) {
            Decision::Independent
        } else {
            Decision::Dependent
        })
    }
}

// 1 -> 2 <- 3, 2 -> 4. Conditioning on 4 opens the collider.
fn fork_tail(x: u64, y: u64, given: &[u64]) -> bool {
    match (x, y) {
        (1, 3) => given.is_empty(),
        (1 | 3, 4) => given.contains(&2),
        _ => false,
    }
}

#[test]
fn collider_and_propagation_survive_every_column_permutation() -> Test {
    let expected =
        PcStable.discover(&request(&[1, 2, 3, 4])?, &mut Oracle(fork_tail))?;
    let directions: Vec<_> = expected
        .graph()
        .edges()
        .iter()
        .filter_map(|edge| edge.direction())
        .map(|(x, y)| (x.key(), y.key()))
        .collect();
    assert_eq!(directions, [(1, 2), (3, 2), (2, 4)]);
    assert_eq!(expected.graph().edges().len(), 3);
    let mut cases = 0;
    for a in 1..=4 {
        for b in 1..=4 {
            for c in 1..=4 {
                for d in 1..=4 {
                    let keys = [a, b, c, d];
                    if keys
                        .into_iter()
                        .collect::<std::collections::BTreeSet<_>>()
                        .len()
                        == 4
                    {
                        assert_eq!(
                            PcStable.discover(
                                &request(&keys)?,
                                &mut Oracle(fork_tail)
                            )?,
                            expected
                        );
                        cases += 1;
                    }
                }
            }
        }
    }
    assert_eq!(cases, 24);
    Ok(())
}

#[test]
fn chain_with_isolate_has_no_compelled_direction() -> Test {
    let result = PcStable.discover(
        &request(&[1, 2, 3, 4])?,
        &mut Oracle(|x, y, z| y == 4 || ((x, y) == (1, 3) && z.contains(&2))),
    )?;
    assert_eq!(result.graph().variables().len(), 4);
    assert_eq!(result.graph().edges().len(), 2);
    assert!(
        result
            .graph()
            .edges()
            .iter()
            .all(|edge| edge.direction().is_none())
    );
    assert_eq!(
        result.triples().values().copied().collect::<Vec<_>>(),
        [Classification::NonCollider]
    );
    Ok(())
}

#[test]
fn competing_separators_preserve_ambiguity() -> Test {
    let result = PcStable.discover(
        &request(&[1, 2, 3])?,
        &mut Oracle(|x, y, _| (x, y) == (1, 3)),
    )?;
    assert_eq!(
        result.triples().values().copied().collect::<Vec<_>>(),
        [Classification::Ambiguous]
    );
    assert!(
        result
            .graph()
            .edges()
            .iter()
            .all(|edge| edge.direction().is_none())
    );
    assert_eq!(
        result
            .tests()
            .iter()
            .filter(|(_, value)| **value == Decision::Independent)
            .count(),
        2
    );
    Ok(())
}
