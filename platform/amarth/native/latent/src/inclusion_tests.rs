//! Selection can mask different preselection populations.
use amarth_graph::{CheckedGraph, Role, VariableId};

use crate::hypothesis_tests::{dag, evidence, study};
use crate::*;

type Test = Result<(), Box<dyn std::error::Error>>;

fn fixture(
    extra: bool,
) -> Result<(CheckedGraph, [VariableId; 3], Evidence), amarth_graph::GraphError>
{
    let s = study(1, 1)?;
    let [x, d, y, c] = [
        VariableId::new(s, 4)?,
        VariableId::new(s, 3)?,
        VariableId::new(s, 2)?,
        VariableId::new(s, 1)?,
    ];
    let mut arrows = vec![(x, d), (y, d)];
    if extra {
        arrows.push((c, d));
    }
    let graph = dag(
        s,
        &[
            (x, Role::Observed),
            (y, Role::Observed),
            (d, Role::Selection),
            (c, Role::Context),
        ],
        &arrows,
    )?;
    let mut basis = evidence(s)?;
    basis.search = Search::Proposed(s.revision());
    Ok((graph, [x, d, y], basis))
}

#[test]
fn matching_selected_laws_hide_different_support() -> Test {
    let (graph, ids, basis) = fixture(false)?;
    let selection = explain(&graph, ids, Mechanism::Inclusion, basis)?;
    let first =
        compare_inclusion(&selection, [1; 4], [1, 0, 0, 1], [9, 0, 0, 9])?;
    let second = compare_inclusion(
        &selection,
        [1, 0, 0, 1],
        [1, 0, 0, 1],
        [9, 0, 0, 9],
    )?;
    assert!(first.matches_rival && second.matches_rival);
    assert!(first.selection_shift && !second.selection_shift);
    use CellSupport::{MissingFromFrame, Removed, Retained};
    assert_eq!(first.support, [Retained, Removed, Removed, Retained]);
    assert_eq!(
        second.support,
        [Retained, MissingFromFrame, MissingFromFrame, Retained]
    );
    assert_eq!(first.variables, ids);
    assert_eq!(first.evidence, basis);
    Ok(())
}

#[test]
fn cell_order_and_large_counts_do_not_collapse() -> Test {
    let (graph, ids, basis) = fixture(false)?;
    let selection = explain(&graph, ids, Mechanism::Inclusion, basis)?;
    let n = u32::MAX;
    let a = [n, n - 1, n, n];
    let b = [n, n, n - 1, n];
    let report = compare_inclusion(&selection, [n; 4], a, b)?;
    assert!(!report.matches_rival && report.selection_shift);
    assert!(compare_inclusion(&selection, a, a, a)?.matches_rival);
    assert_eq!(
        compare_inclusion(&selection, [1; 4], [1, 0, 1, 1], [1; 4])?.support,
        [
            CellSupport::Retained,
            CellSupport::Removed,
            CellSupport::Retained,
            CellSupport::Retained
        ]
    );
    Ok(())
}

#[test]
fn inclusion_rejects_empty_inconsistent_and_incomplete_frames() -> Test {
    let (graph, ids, basis) = fixture(false)?;
    let selection = explain(&graph, ids, Mechanism::Inclusion, basis)?;
    for (frame, selected, rival) in [
        ([0; 4], [0; 4], [1; 4]),
        ([1; 4], [0; 4], [1; 4]),
        ([1; 4], [1; 4], [0; 4]),
        ([1; 4], [0, 2, 0, 0], [1; 4]),
    ] {
        assert_eq!(
            compare_inclusion(&selection, frame, selected, rival),
            Err(Error::InvalidDesign)
        );
    }
    let (extra, ids, basis) = fixture(true)?;
    let incomplete = explain(&extra, ids, Mechanism::Inclusion, basis)?;
    assert_eq!(
        compare_inclusion(&incomplete, [1; 4], [1; 4], [1; 4]),
        Err(Error::InvalidDesign)
    );
    let blocked = explain(
        &graph,
        ids,
        Mechanism::Inclusion,
        Evidence {
            search: Search::Undistinguished(basis.assumptions),
            ..basis
        },
    )?;
    assert_eq!(
        compare_inclusion(&blocked, [1; 4], [1; 4], [1; 4]),
        Err(Error::InvalidDesign)
    );
    Ok(())
}

#[test]
fn cross_products_agree_with_reduced_integer_cells() -> Test {
    let (graph, ids, basis) = fixture(false)?;
    let selection = explain(&graph, ids, Mechanism::Inclusion, basis)?;
    let decode = |mut code: u32| {
        std::array::from_fn(|_| {
            let n = code % 3;
            code /= 3;
            n
        })
    };
    let reduce = |cells: [u32; 4]| {
        let divisor = cells.into_iter().fold(0, |mut a, mut b| {
            while b != 0 {
                (a, b) = (b, a % b);
            }
            a
        });
        cells.map(|n| n / divisor)
    };
    for a in 1..81 {
        for b in 1..81 {
            let selected = decode(a);
            let rival = decode(b);
            let report =
                compare_inclusion(&selection, [2; 4], selected, rival)?;
            assert_eq!(
                report.matches_rival,
                reduce(selected) == reduce(rival)
            );
            assert_eq!(report.selection_shift, reduce(selected) != [1; 4]);
        }
    }
    Ok(())
}
