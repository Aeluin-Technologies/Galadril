//! Analytic d-separation oracles, independent of the discovery implementation.
use amarth_graph::{
    Domain, GraphError, Revision, Role, Scope, Study, Variable, VariableId,
};

use super::*;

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
        .edges()
        .iter()
        .filter_map(|edge| edge.direction())
        .map(|(x, y)| (x.key(), y.key()))
        .collect();
    assert_eq!(directions, [(1, 2), (3, 2), (2, 4)]);
    assert_eq!(expected.edges().len(), 3);
    let mut cases = 0;
    for a in 1..=4 {
        for b in 1..=4 {
            for c in 1..=4 {
                for d in 1..=4 {
                    let keys = [a, b, c, d];
                    if keys
                        .into_iter()
                        .collect::<std::collections::BTreeSet<_>>()
                        .len() ==
                        4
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
    assert_eq!(result.variables().len(), 4);
    assert_eq!(result.edges().len(), 2);
    assert!(result.edges().iter().all(|edge| edge.direction().is_none()));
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
    assert!(result.edges().iter().all(|edge| edge.direction().is_none()));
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

#[test]
fn freezes_neighbors_even_when_both_incident_edges_disappear() -> Test {
    // At depth one 1-2 and 1-3 disappear first. An in-place sweep would
    // then lose the only separating witness for 2-3.
    let result = PcStable.discover(
        &request(&[1, 2, 3])?,
        &mut Oracle(|_, _, z| z.len() == 1),
    )?;
    assert!(result.edges().is_empty());
    assert_eq!(result.cost().attempted, 6);
    assert_eq!(result.cost().deepest, Some(1));
    assert_eq!(result.tests().len(), 6);
    Ok(())
}

#[test]
fn honors_asymmetric_pool_and_rejects_conflicting_heads() -> Test {
    // 1-2-3 with the extra 3-4 adjacency. Only 3 can supply the {4} test.
    let result = PcStable.discover(
        &request(&[1, 2, 3, 4])?,
        &mut Oracle(|x, y, z| match (x, y) {
            (1 | 2, 4) => true,
            (1, 3) => z == [4],
            _ => false,
        }),
    )?;
    assert_eq!(result.edges().len(), 3);
    assert!(result.tests().keys().any(|q| q.left.key() == 1 &&
        q.right.key() == 3 &&
        q.given.iter().map(|id| id.key()).eq([4])));
    assert_eq!(
        PcStable.discover(
            &request(&[1, 2, 3, 4])?,
            &mut Oracle(|x, y, z| match (x, y) {
                (1, 3) | (2, 4) => z.is_empty(),
                (1, 4) => true,
                _ => false,
            })
        ),
        Err(Error::Conflict)
    );
    Ok(())
}

#[test]
fn costs_distinguish_empty_missing_and_truncated() -> Test {
    let mut oracle = Oracle(|_, _, _| true);
    assert_eq!(
        PcStable.discover(&request(&[1])?, &mut oracle),
        Err(Error::NoPairs)
    );
    let mut r = request(&[1, 2, 3])?;
    r.budget.depth = 0;
    let empty = PcStable.discover(&r, &mut oracle)?;
    assert_eq!(empty.cost().attempted, 3);
    assert!(empty.edges().is_empty());
    assert!(
        matches!(PcStable.discover(&r,&mut Oracle(|_,_,_|false)),Err(Error::Incomplete(c)) if c.deepest==Some(0))
    );
    r.budget.tests = 2;
    assert!(
        matches!(PcStable.discover(&r,&mut oracle),Err(Error::Incomplete(c)) if c.attempted==2)
    );
    r.budget.steps = 1;
    assert!(
        matches!(PcStable.discover(&r,&mut oracle),Err(Error::Incomplete(c)) if c.steps==1&&c.attempted==0)
    );
    Ok(())
}

struct Interrupt {
    after: usize,
    calls: usize,
    stop: Stop,
}
impl Evidence for Interrupt {
    fn check(&self, _: &Request) -> Result<(), Stop> {
        if self.calls >= self.after {
            Err(self.stop)
        } else {
            Ok(())
        }
    }

    fn test(&mut self, _: &Query) -> Result<Decision, Stop> {
        self.calls += 1;
        if matches!(self.stop, Stop::Denied | Stop::Cancelled) {
            Ok(Decision::Independent)
        } else {
            Err(self.stop)
        }
    }
}

#[test]
fn live_revocation_and_cancellation_discard_even_the_last_answer() -> Test {
    let r = request(&[1, 2, 3])?;
    for stop in [Stop::Denied, Stop::Cancelled] {
        for after in 0..=3 {
            let mut session = Interrupt {
                after,
                calls: 0,
                stop,
            };
            assert_eq!(
                PcStable.discover(&r, &mut session),
                Err(Error::Stopped(stop))
            );
            assert_eq!(session.calls, after);
        }
    }
    let retry = PcStable.discover(&r, &mut Oracle(|_, _, _| true))?;
    assert_eq!(retry.cost().attempted, 3);
    for stop in [Stop::Unavailable, Stop::InvalidResponse, Stop::Failed] {
        let mut session = Interrupt {
            after: 2,
            calls: 0,
            stop,
        };
        assert!(
            matches!(PcStable.discover(&r,&mut session),Err(Error::Test(reason,c)) if stop==reason&&c.attempted==1)
        );
    }
    Ok(())
}

#[test]
fn incompatible_design_and_foreign_handles_fail_before_ci() -> Test {
    let mut session = Interrupt {
        after: 1,
        calls: 0,
        stop: Stop::Denied,
    };
    let mut r = request(&[1, 2])?;
    r.premises.faithful = None;
    let mut confounded = request(&[1, 2])?;
    confounded.premises.sufficient = Some(false);
    let mut foreign = request(&[1, 2])?;
    foreign.protocol = Revision::new(Scope::new(9, 2, 3, 4)?, 3, 1)?;
    let mut stale = request(&[1, 2])?;
    let old = Study::new(
        stale.study.revision(),
        Revision::new(stale.study.scope(), 2, 2)?,
    )?;
    stale.variables.push(Variable::new(
        VariableId::new(old, 3)?,
        Domain::Binary,
        Role::Observed,
    )?);
    for invalid in [r, confounded, foreign, stale, request(&[1, 1])?] {
        assert_eq!(
            PcStable.discover(&invalid, &mut session),
            Err(Error::Incompatible)
        );
    }
    assert_eq!(session.calls, 0);
    Ok(())
}

struct Separation(amarth_graph::CheckedGraph);

impl Evidence for Separation {
    fn check(&self, r: &Request) -> Result<(), Stop> {
        if self.0.study() == r.study {
            Ok(())
        } else {
            Err(Stop::Denied)
        }
    }

    fn test(&mut self, query: &Query) -> Result<Decision, Stop> {
        match self.0.separated(query.left, query.right, &query.given) {
            Ok(true) => Ok(Decision::Independent),
            Ok(false) => Ok(Decision::Dependent),
            Err(_) => Err(Stop::Failed),
        }
    }
}

#[test]
fn recover_every_four_vertex_dag_class_from_separation_only() -> Test {
    use amarth_graph::{CandidateGraph, Edge, Family, Limits};
    let r = request(&[1, 2, 3, 4])?;
    let mut cases = 0;
    for mut assignment in 0..3_usize.pow(6) {
        let mut edges = Vec::new();
        for (x, y) in [(1, 2), (1, 3), (1, 4), (2, 3), (2, 4), (3, 4)] {
            let a = VariableId::new(r.study, x)?;
            let b = VariableId::new(r.study, y)?;
            match assignment % 3 {
                1 => edges.push(Edge::directed(a, b, r.protocol)?),
                2 => edges.push(Edge::directed(b, a, r.protocol)?),
                _ => {},
            }
            assignment /= 3;
        }
        let source = CandidateGraph::new(
            r.study,
            r.protocol,
            Family::Dag,
            r.variables.clone(),
            edges,
            Limits::default(),
        )?;
        let mut oracle = match source.validate() {
            Ok(g) => Separation(g),
            Err(GraphError::Cycle) => continue,
            Err(error) => return Err(error.into()),
        };
        let result = PcStable.discover(&r, &mut oracle)?;
        let graph = result.checked_class()?.ok_or(GraphError::NotCanonical)?;
        assert_eq!(graph.edges().len(), oracle.0.edges().len());
        for (edge, true_edge) in graph.edges().iter().zip(oracle.0.edges()) {
            assert_eq!(
                (edge.left(), edge.right()),
                (true_edge.left(), true_edge.right())
            );
            if edge.direction().is_some() {
                assert_eq!(edge.direction(), true_edge.direction())
            }
        }
        for (&(a, m, b), &classification) in result.triples() {
            let arrow = |x| {
                oracle
                    .0
                    .edges()
                    .iter()
                    .any(|e| e.direction() == Some((x, m)))
            };
            let expected = if arrow(a) && arrow(b) {
                Classification::Collider
            } else {
                Classification::NonCollider
            };
            assert_eq!(classification, expected);
        }
        cases += 1;
    }
    assert_eq!(cases, 543);
    Ok(())
}

#[test]
fn ambiguity_and_exhausted_validation_cannot_promote_a_candidate() -> Test {
    let ambiguous = PcStable.discover(
        &request(&[3, 1, 2])?,
        &mut Oracle(|x, y, _| (x, y) == (1, 3)),
    )?;
    assert_eq!(ambiguous.checked_class()?, None);
    let large = PcStable.discover(
        &request(&[1, 2, 3, 4, 5, 6, 7, 8, 9])?,
        &mut Oracle(|_, _, _| true),
    )?;
    assert_eq!(large.checked_class(), Err(GraphError::Budget));
    Ok(())
}

mod relational;
