//! Finite oracle comparison over a shared, bipartite relationship skeleton.
use amarth_graph::{
    Cardinality, Grounding, Limits, Mark, Member, RelationalRule,
    Relationship, Skeleton,
};

use super::*;
use crate::relational::*;

fn ground(r: &Request, links: &[(u64, u64)]) -> Result<Grounding, GraphError> {
    let pin = |key| Revision::new(r.study.scope(), key, 1);
    let mut members = Vec::new();
    for &v in &r.variables {
        let key = v.id().key();
        let entity = pin(10 + key)?;
        members.push(if key % 2 == 1 {
            Member::Terminal(entity, v)
        } else {
            Member::Base(entity, v)
        });
    }
    let links = links
        .iter()
        .map(|&(a, b)| {
            Ok(Relationship {
                occurrence: pin(100 + 10 * a + b)?,
                terminal: pin(10 + a)?,
                base: pin(10 + b)?,
            })
        })
        .collect::<Result<_, GraphError>>()?;
    let skeleton = Skeleton {
        revision: pin(5)?,
        members,
        links,
    };
    RelationalRule {
        schema: pin(6)?,
        dependency: pin(7)?,
        terminal: Domain::Binary,
        base: Domain::Binary,
        terminal_cardinality: Cardinality::Many,
        base_cardinality: Cardinality::Many,
    }
    .ground(r.study, pin(8)?, &skeleton, Limits::default())
}

fn design() -> Design {
    Design {
        complete_skeleton: Some(true),
        no_latent_descendants: Some(true),
        synthetic_oracle: Some(true),
        max_paths: 100,
        max_assignments: 1000,
        max_lookups: 20000,
    }
}

fn study_request() -> Result<Request, GraphError> {
    let mut r = request(&[1, 2, 3, 4])?;
    r.premises.sufficient = None;
    r.premises.independent_units = None;
    Ok(r)
}

const LINKS: &[(u64, u64)] = &[(1, 2), (1, 4), (3, 2), (3, 4)];

#[test]
fn collider_marks_and_separations_follow_every_supported_path() -> Test {
    let r = study_request()?;
    let g = ground(&r, LINKS)?;
    let result = project(&r, &g, design(), &mut Oracle(fork_tail))?;
    assert_eq!(result.tests.len(), 24);
    assert_eq!(result.edges.len(), 3);
    assert_eq!(result.paths.len(), 16);
    let mut forward = 0;
    let mut reverse = 0;
    for path in &result.paths {
        match (path.origin.key(), path.end.key()) {
            (2, 4) => {
                forward += 1;
                assert_eq!(path.marks, Some((Mark::Tail, Mark::Head)));
            },
            (4, 2) => {
                reverse += 1;
                assert_eq!(path.marks, Some((Mark::Head, Mark::Tail)));
            },
            (1, 2) | (3, 2) => {
                assert_eq!(path.marks, Some((Mark::Circle, Mark::Head)))
            },
            (1, 4) | (3, 4) | (1, 3) => assert_eq!(path.marks, None),
            _ => {},
        }
    }
    assert_eq!((forward, reverse), (2, 2));
    Ok(())
}

#[test]
fn disconnected_coordinates_require_observed_separation() -> Test {
    let r = study_request()?;
    let g = ground(&r, &[(1, 2)])?;
    let result =
        project(&r, &g, design(), &mut Oracle(|x, y, _| (x, y) != (1, 2)))?;
    assert_eq!(result.variables.len(), 4);
    assert_eq!(result.paths.len(), 2);
    assert_eq!(result.tests.len(), 24);
    assert_eq!(result.edges.len(), 1);
    assert_eq!(
        project(&r, &g, design(), &mut Oracle(fork_tail)),
        Err(Error::Incompatible)
    );
    Ok(())
}

#[test]
fn no_partial_invariants_when_a_limit_or_premise_fails() -> Test {
    let mut r = study_request()?;
    let g = ground(&r, LINKS)?;
    let normal = design();
    for d in [
        Design {
            max_paths: 15,
            ..normal
        },
        Design {
            max_assignments: 26,
            ..normal
        },
        Design {
            max_lookups: 1,
            ..normal
        },
    ] {
        assert!(matches!(
            project(&r, &g, d, &mut Oracle(fork_tail)),
            Err(Error::Incomplete(_))
        ));
    }
    for d in [
        Design {
            complete_skeleton: None,
            ..normal
        },
        Design {
            synthetic_oracle: Some(false),
            ..normal
        },
        Design {
            no_latent_descendants: None,
            ..normal
        },
    ] {
        assert_eq!(
            project(&r, &g, d, &mut Oracle(fork_tail)),
            Err(Error::Incompatible)
        );
    }
    r.budget.tests = 23;
    assert!(
        matches!(project(&r,&g,normal,&mut Oracle(fork_tail)),Err(Error::Incomplete(c)) if c.attempted==23)
    );
    Ok(())
}

#[test]
fn removing_one_shared_link_retains_the_other_support() -> Test {
    let r = study_request()?;
    let g = ground(&r, &[(1, 2), (3, 2), (3, 4)])?;
    let result = project(&r, &g, design(), &mut Oracle(fork_tail))?;
    let forward: Vec<_> = result
        .paths
        .iter()
        .filter(|p| p.origin.key() == 2 && p.end.key() == 4)
        .collect();
    assert_eq!(forward.len(), 1);
    let path = forward.first().ok_or(Error::Conflict)?;
    assert_eq!(path.first.key(), 132);
    assert_eq!(
        path.extension.map(|(via, link)| (via.key(), link.key())),
        Some((3, 134))
    );
    assert_eq!(path.marks, Some((Mark::Tail, Mark::Head)));
    Ok(())
}

#[test]
fn compare_all_four_coordinate_forward_dags_to_independent_source() -> Test {
    use amarth_graph::{CandidateGraph, Edge, Family};
    let r = study_request()?;
    let g = ground(&r, LINKS)?;
    for mask in 0..64 {
        let mut edges = Vec::new();
        for (index, (x, y)) in [(1, 2), (1, 3), (1, 4), (2, 3), (2, 4), (3, 4)]
            .iter()
            .copied()
            .enumerate()
        {
            if mask & (1 << index) != 0 {
                edges.push(Edge::directed(
                    VariableId::new(r.study, x)?,
                    VariableId::new(r.study, y)?,
                    r.protocol,
                )?);
            }
        }
        let source = CandidateGraph::new(
            r.study,
            r.protocol,
            Family::Dag,
            r.variables.clone(),
            edges,
            Limits::default(),
        )?
        .validate()?;
        let mut oracle = Separation(source);
        let result = project(&r, &g, design(), &mut oracle)?;
        assert_eq!(result.edges.len(), oracle.0.edges().len());
        for (edge, truth) in result.edges.iter().zip(oracle.0.edges()) {
            assert_eq!(
                (edge.left(), edge.right()),
                (truth.left(), truth.right())
            );
            assert!(
                edge.at_left() == Mark::Circle ||
                    edge.at_left() == truth.at_left()
            );
            assert!(
                edge.at_right() == Mark::Circle ||
                    edge.at_right() == truth.at_right()
            );
        }
    }
    Ok(())
}

struct Restricted(Revision);

impl Evidence for Restricted {
    fn check(&self, _: &Request) -> Result<(), Stop> {
        Ok(())
    }

    fn test(&mut self, _: &Query) -> Result<Decision, Stop> {
        Err(Stop::Failed)
    }
}
impl GroundOracle for Restricted {
    fn check_grounding(&self, g: &Grounding, _: Design) -> Result<(), Stop> {
        if self.0 == g.skeleton() {
            Ok(())
        } else {
            Err(Stop::Denied)
        }
    }
}

impl GroundOracle for Oracle {
    fn check_grounding(&self, _: &Grounding, _: Design) -> Result<(), Stop> {
        Ok(())
    }
}
impl GroundOracle for Separation {
    fn check_grounding(&self, _: &Grounding, _: Design) -> Result<(), Stop> {
        Ok(())
    }
}

#[test]
fn reject_a_different_skeleton_even_with_the_same_study() -> Test {
    let r = study_request()?;
    let g = ground(&r, LINKS)?;
    let mut denied = Restricted(Revision::new(r.study.scope(), 5, 2)?);
    assert_eq!(
        project(&r, &g, design(), &mut denied),
        Err(Error::Stopped(Stop::Denied))
    );
    Ok(())
}

#[test]
fn shared_hidden_parent_compels_two_heads_without_exposing_its_coordinate()
-> Test {
    use amarth_graph::{CandidateGraph, Edge, Family};
    let r = study_request()?;
    let g = ground(&r, LINKS)?;
    let id = |k| VariableId::new(r.study, k);
    let mut variables = r.variables.clone();
    variables.push(Variable::new(id(5)?, Domain::Binary, Role::Hidden)?);
    let mut edges = Vec::new();
    for (x, y) in [(1, 2), (3, 4), (5, 2), (5, 4)] {
        edges.push(Edge::directed(id(x)?, id(y)?, r.protocol)?);
    }
    let dag = CandidateGraph::new(
        r.study,
        r.protocol,
        Family::Dag,
        variables,
        edges,
        Limits::default(),
    )?
    .validate()?;
    let result = project(&r, &g, design(), &mut Separation(dag))?;
    assert_eq!(result.variables.len(), 4);
    assert_eq!(result.edges.len(), 3);
    assert_eq!(result.assignments, 27);
    let mut manifestations = 0;
    for path in &result.paths {
        if matches!((path.origin.key(), path.end.key()), (2, 4) | (4, 2)) {
            assert_eq!(path.marks, Some((Mark::Head, Mark::Head)));
            manifestations += 1;
        }
    }
    assert_eq!(manifestations, 4);
    let latent = id(5)?;
    assert!(result.tests.keys().all(|q| q.left != latent &&
        q.right != latent &&
        !q.given.contains(&latent)));
    Ok(())
}

#[test]
fn all_sixteen_bipartite_skeletons_match_independent_path_enumeration() -> Test
{
    use std::collections::BTreeSet;
    let r = study_request()?;
    for mask in 0..16 {
        let mut links: Vec<_> = LINKS
            .iter()
            .copied()
            .enumerate()
            .filter(|(i, _)| mask & (1 << i) != 0)
            .map(|(_, edge)| edge)
            .collect();
        let g = ground(&r, &links)?;
        let result = project(&r, &g, design(), &mut Oracle(|_, _, _| true))?;
        let adjacent =
            |x, y| links.contains(&(x, y)) || links.contains(&(y, x));
        let mut expected = BTreeSet::new();
        for x in 1..=4 {
            for y in 1..=4 {
                if x == y {
                    continue;
                }
                if adjacent(x, y) {
                    expected.insert((x, None, y));
                }
                for m in 1..=4 {
                    if adjacent(x, m) && adjacent(m, y) {
                        expected.insert((x, Some(m), y));
                    }
                }
            }
        }
        let actual: BTreeSet<_> = result
            .paths
            .iter()
            .map(|p| {
                (
                    p.origin.key(),
                    p.extension.map(|(via, _)| via.key()),
                    p.end.key(),
                )
            })
            .collect();
        assert_eq!(actual, expected);
        assert_eq!(actual.len(), result.paths.len());
        assert!(result.paths.iter().all(|p| p.marks.is_none()));
        links.reverse();
        assert_eq!(
            project(
                &r,
                &ground(&r, &links)?,
                design(),
                &mut Oracle(|_, _, _| true)
            )?,
            result
        );
    }
    Ok(())
}
