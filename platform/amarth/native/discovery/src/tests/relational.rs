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
