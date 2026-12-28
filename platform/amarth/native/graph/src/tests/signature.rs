//! Separation receipt agreement with the independent path traversal.

use super::*;

#[test]
fn every_eight_vertex_mag_query_matches_path_search() -> Result<(), GraphError>
{
    let ids = nodes::<8>()?;
    let p = study()?.revision();
    let [
        (a, _),
        (b, _),
        (c, _),
        (d, _),
        (e, _),
        (f, _),
        (g, _),
        (h, _),
    ] = ids;
    let edges = vec![
        Edge::directed(a, c, p)?,
        Edge::directed(b, c, p)?,
        Edge::directed(c, d, p)?,
        Edge::bidirected(d, e, p)?,
        Edge::directed(f, e, p)?,
        Edge::directed(f, g, p)?,
        Edge::directed(g, h, p)?,
    ];
    let mag = graph(Family::Mag, &ids, edges)?.validate()?;
    let mut queries = 0;
    for &(x, _) in &ids {
        for &(y, _) in &ids {
            if x >= y {
                continue;
            }
            let others = ids
                .iter()
                .rev()
                .map(|(key, _)| *key)
                .filter(|&key| key != x && key != y);
            for mask in 0u64..64 {
                let given: Vec<_> = others
                    .clone()
                    .enumerate()
                    .filter_map(|(i, key)| {
                        (mask & (1 << i) != 0).then_some(key)
                    })
                    .collect();
                let expected = mag.separated(x, y, &given)?;
                assert_eq!(mag.signature_separated(x, y, &given)?, expected);
                assert_eq!(mag.signature_separated(y, x, &given)?, expected);
                queries += 1;
            }
        }
    }
    assert_eq!(queries, 1792);
    Ok(())
}

#[test]
fn class_lookup_never_orients_ambiguous_endpoints() -> Result<(), GraphError> {
    let ids = nodes::<3>()?;
    let [(x, _), (y, _), (z, _)] = ids;
    let p = study()?.revision();
    for (family, mark) in
        [(Family::Cpdag, Mark::Tail), (Family::Pag, Mark::Circle)]
    {
        let edges = vec![
            Edge::new(x, mark, z, Mark::Head, p)?,
            Edge::new(y, mark, z, Mark::Head, p)?,
        ];
        let class = graph(family, &ids, edges)?.validate()?;
        assert!(class.signature_separated(x, y, &[])?);
        assert!(!class.signature_separated(x, y, &[z])?);
        assert_eq!(class.separated(x, y, &[]), Err(GraphError::Incompatible));
        for given in [&[z, z][..], &[x], &[y]] {
            assert_eq!(
                class.signature_separated(x, y, given),
                Err(GraphError::InvalidValue)
            );
        }
        assert_eq!(
            class.signature_separated(x, x, &[]),
            Err(GraphError::InvalidValue)
        );
        let other = Study::new(p, Revision::new(p.scope(), 2, 99)?)?;
        let foreign = VariableId::new(other, 3)?;
        assert_eq!(
            class.signature_separated(x, y, &[foreign]),
            Err(GraphError::UnknownVertex)
        );
    }
    let dag = graph(Family::Dag, &ids, vec![])?.validate()?;
    assert_eq!(
        dag.signature_separated(x, y, &[]),
        Err(GraphError::Incompatible)
    );
    Ok(())
}

#[test]
fn two_vertex_boundary_and_oversized_queries() -> Result<(), GraphError> {
    let [(x, _), (y, _)] = nodes::<2>()?;
    let mag = pair(Family::Mag, Mark::Tail, Mark::Head)?.validate()?;
    assert!(!mag.signature_separated(y, x, &[])?);
    assert_eq!(
        mag.signature_separated(y, x, &[x]),
        Err(GraphError::InvalidValue)
    );
    let class = graph(
        Family::Pag,
        &[(y, Role::Observed), (x, Role::Observed)],
        vec![],
    )?
    .validate()?;
    assert!(class.signature_separated(x, y, &[])?);
    Ok(())
}
