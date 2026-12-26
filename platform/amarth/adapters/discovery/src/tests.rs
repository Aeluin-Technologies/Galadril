//! Locked Tigramite differential vectors. See README for the generator.
use amarth_graph::{Domain, GraphError, Scope};

use super::*;

type Test = Result<(), Box<dyn std::error::Error>>;

fn profile() -> Result<Profile, GraphError> {
    let scope = Scope::new(1, 2, 3, 4)?;
    let study =
        Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)?;
    let variable = |key| {
        Variable::new(
            VariableId::new(study, key)?,
            Domain::Real,
            Role::Observed,
        )
    };
    Ok(Profile {
        study,
        protocol: Revision::new(scope, 3, 1)?,
        variables: vec![variable(1)?, variable(2)?],
        max_lag: 2,
        correction: Correction::LaggedBh,
        stage: Stage::Final,
        assumptions: Assumptions {
            regular_sampling: Some(true),
            stationary: Some(true),
            sufficient: Some(true),
            faithful: Some(true),
            markov: Some(true),
            within_tick_acyclic: Some(true),
            adequate_history: Some(true),
            valid_serial_ci: Some(true),
            selection_free: Some(true),
        },
    })
}

fn fixture(p: &Profile) -> Result<Frame<'static>, GraphError> {
    let x = VariableId::new(p.study, 1)?;
    let y = VariableId::new(p.study, 2)?;
    let rows = [
        (x, x, 0_i64, "", 1., 0.),
        (x, x, 1, "", 0.31096944849462116, -0.058488978519096305),
        (x, x, 2, "", 0.8428689111526777, 0.01511664277772981),
        (x, y, 0, "-->", 1.220288317135862e-35, 0.5204555141022749),
        (x, y, 1, "-->", 1.9495908423166625e-39, 0.550100962525895),
        (x, y, 2, "-->", 2.2325581336175817e-19, -0.396208037417765),
        (y, x, 0, "<--", 1.220288317135862e-35, 0.5204555141022749),
        (y, x, 1, "", 0.9927694716039485, 0.00040918177506471184),
        (y, x, 2, "", 0.7280026228031037, -0.027256204068107553),
        (y, y, 0, "", 1., 0.),
        (y, y, 1, "", 0.31096944849462116, -0.06147285995899758),
        (y, y, 2, "-->", 2.097374262191137e-06, -0.22046841853522897),
    ];
    let cells = rows
        .into_iter()
        .map(|(a, b, lag, mark, p_matrix, val_matrix)| RawCell {
            source: a.at(-lag),
            target: b.at(0),
            mark,
            p_matrix,
            val_matrix,
            separator: if a == x && b == x && lag == 1 {
                vec![y.at(0)]
            } else {
                vec![]
            },
        })
        .collect();
    Ok(Frame {
        profile: p.clone(),
        method: "run_pcmciplus",
        version: "5.2.10.1",
        fdr_method: "fdr_bh",
        axes: ["source", "target", "lag"],
        cells,
        ambiguous_triples: Vec::new(),
    })
}

#[test]
fn preserve_every_cell_with_mixed_significance_and_self_history() -> Test {
    let p = profile()?;
    let frame = fixture(&p)?;
    let result = import(&p, &frame)?;
    assert_eq!(result.cells().len(), 12);
    for (actual, expected) in result.cells().iter().zip(&frame.cells) {
        assert_eq!(
            (actual.source, actual.target),
            (expected.source, expected.target)
        );
        assert_eq!(actual.statistic, expected.val_matrix);
        assert_eq!(actual.mark.code(), expected.mark);
        assert_eq!(actual.separator, expected.separator);
        let significance = if actual.source == actual.target {
            Significance::DiagonalPlaceholder
        } else if actual.source.tick() == Some(0) {
            Significance::RawP(expected.p_matrix)
        } else {
            Significance::AdjustedQ(expected.p_matrix)
        };
        assert_eq!(actual.significance, significance);
    }
    let links: Vec<_> = result
        .cells()
        .iter()
        .filter(|c| c.mark == Code::Forward)
        .map(|c| (c.source.key(), c.target.key(), c.source.tick()))
        .collect();
    assert_eq!(
        links,
        [
            (1, 2, Some(0)),
            (1, 2, Some(-1)),
            (1, 2, Some(-2)),
            (2, 2, Some(-2))
        ]
    );
    Ok(())
}

const RAW_P: [f64; 12] = [
    1.,
    0.19435590530913824,
    0.737510297258593,
    1.220288317135862e-35,
    2.436988552895828e-40,
    5.581395334043954e-20,
    1.220288317135862e-35,
    0.9927694716039485,
    0.5460019671023277,
    1.,
    0.17296343671953954,
    7.865153483216763e-07,
];

#[test]
fn never_infer_raw_values_from_the_corrected_matrix() -> Test {
    let mut p = profile()?;
    let mut f = fixture(&p)?;
    p.correction = Correction::None;
    assert!(import(&p, &f).is_err());
    f.profile = p.clone();
    assert!(import(&p, &f).is_err());
    f.fdr_method = "none";
    for (c, value) in f.cells.iter_mut().zip(RAW_P) {
        c.p_matrix = value;
    }
    let result = import(&p, &f)?;
    for (c, value) in result.cells().iter().zip(RAW_P) {
        if c.source != c.target {
            assert_eq!(c.significance, Significance::RawP(value));
        }
    }
    Ok(())
}

#[test]
fn rejects_alias_transpose_truncation_and_wrong_worker_before_import() -> Test
{
    let p = profile()?;
    let mut f = fixture(&p)?;
    f.axes = ["target", "source", "lag"];
    assert_eq!(import(&p, &f), Err(Error::Layout));
    let mut f = fixture(&p)?;
    f.cells.reverse();
    assert_eq!(import(&p, &f), Err(Error::Layout));
    let mut f = fixture(&p)?;
    f.cells.retain(|c| c.source.tick() != Some(-2));
    assert_eq!(import(&p, &f), Err(Error::Layout));
    let mut f = fixture(&p)?;
    f.method = "run_pcmci";
    assert_eq!(import(&p, &f), Err(Error::Binding));
    let mut f = fixture(&p)?;
    f.version = "5.2";
    assert_eq!(import(&p, &f), Err(Error::Binding));
    let mut f = fixture(&p)?;
    f.profile.protocol = Revision::new(p.study.scope(), 3, 2)?;
    assert_eq!(import(&p, &f), Err(Error::Binding));
    let mut bad = p.clone();
    bad.variables = vec![*p.variables.first().ok_or(Error::Design)?; 2];
    assert_eq!(import(&bad, &fixture(&bad)?), Err(Error::Design));
    let mut bad = p.clone();
    bad.assumptions.stationary = None;
    assert_eq!(import(&bad, &fixture(&bad)?), Err(Error::Design));
    let mut bad = p;
    bad.assumptions.sufficient = Some(false);
    assert_eq!(import(&bad, &fixture(&bad)?), Err(Error::Design));
    Ok(())
}

#[test]
fn a_consistent_permutation_changes_only_storage_order() -> Test {
    let mut p = profile()?;
    let mut f = fixture(&p)?;
    let baseline = import(&p, &f)?;
    p.variables.reverse();
    assert_eq!(import(&p, &f), Err(Error::Binding));
    f.profile = p.clone();
    assert_eq!(import(&p, &f), Err(Error::Layout));
    f.cells.sort_by_key(|c| {
        std::cmp::Reverse((c.source.key(), c.target.key(), c.source.tick()))
    });
    let permuted = import(&p, &f)?;
    assert_eq!(permuted.profile(), &p);
    for cell in baseline.cells() {
        assert!(permuted.cells().contains(cell));
    }
    Ok(())
}

#[test]
fn rejects_bad_numeric_ranges_and_mirrors() -> Test {
    let p = profile()?;
    for value in [f64::NAN, f64::INFINITY, -0.01, 1.01] {
        let mut f = fixture(&p)?;
        f.cells.first_mut().ok_or(Error::Layout)?.p_matrix = value;
        assert_eq!(import(&p, &f), Err(Error::Numeric));
    }
    for value in [f64::NEG_INFINITY, f64::NAN, 1.1, -1.1] {
        let mut f = fixture(&p)?;
        f.cells.last_mut().ok_or(Error::Layout)?.val_matrix = value;
        assert_eq!(import(&p, &f), Err(Error::Numeric));
    }
    let mut f = fixture(&p)?;
    f.cells
        .iter_mut()
        .find(|c| c.mark == "<--")
        .ok_or(Error::Layout)?
        .mark = "-->";
    assert_eq!(import(&p, &f), Err(Error::Mirror));
    let mut f = fixture(&p)?;
    f.cells
        .iter_mut()
        .find(|c| c.mark == "<--")
        .ok_or(Error::Layout)?
        .val_matrix = -0.5;
    assert_eq!(import(&p, &f), Err(Error::Mirror));
    let mut f = fixture(&p)?;
    f.cells.first_mut().ok_or(Error::Layout)?.mark = "o-o";
    assert_eq!(import(&p, &f), Err(Error::Mirror));
    Ok(())
}

#[test]
fn preserve_conflicts_and_unresolved_marks_separately_from_interim_codes()
-> Test {
    let p = profile()?;
    for token in ["x-x", "o-o"] {
        let mut f = fixture(&p)?;
        for c in &mut f.cells {
            if c.source.tick() == Some(0) && c.source != c.target {
                c.mark = token;
            }
        }
        let result = import(&p, &f)?;
        assert_eq!(
            result
                .cells()
                .iter()
                .filter(|c| c.mark.code() == token)
                .count(),
            2
        );
    }
    for token in ["<--", "o-o", "x-x", "-?>", "<->", "unknown"] {
        let mut f = fixture(&p)?;
        f.cells.last_mut().ok_or(Error::Layout)?.mark = token;
        assert_eq!(import(&p, &f), Err(Error::Mark));
    }
    Ok(())
}

#[test]
fn retain_temporal_triples_and_reject_invalid_occurrences() -> Test {
    let p = profile()?;
    let mut f = fixture(&p)?;
    let x = VariableId::new(p.study, 1)?;
    let y = VariableId::new(p.study, 2)?;
    f.ambiguous_triples.push((x.at(-1), y.at(0), x.at(0)));
    let tensor = import(&p, &f)?;
    assert_eq!(tensor.ambiguous_triples(), &f.ambiguous_triples);
    f.ambiguous_triples.push((y.at(-1), x.at(0), y.at(0)));
    assert_eq!(import(&p, &f), Err(Error::Witness));
    for variable in [x.at(-3), y.at(1), y, VariableId::new(p.study, 7)?.at(0)]
    {
        let mut bad = fixture(&p)?;
        bad.cells
            .last_mut()
            .ok_or(Error::Layout)?
            .separator
            .push(variable);
        assert_eq!(import(&p, &bad), Err(Error::Witness));
    }
    Ok(())
}

#[test]
fn refuse_a_directed_within_tick_cycle() -> Test {
    let mut p = profile()?;
    p.variables.push(Variable::new(
        VariableId::new(p.study, 3)?,
        Domain::Real,
        Role::Observed,
    )?);
    let mut f = fixture(&p)?;
    f.cells.clear();
    for a in &p.variables {
        for b in &p.variables {
            for lag in 0..=2 {
                let mark = if lag > 0 || a == b {
                    ""
                } else if a.id().key() % 3 + 1 == b.id().key() {
                    "-->"
                } else {
                    "<--"
                };
                f.cells.push(RawCell {
                    source: a.id().at(-lag),
                    target: b.id().at(0),
                    mark,
                    p_matrix: 1.,
                    val_matrix: 0.,
                    separator: vec![],
                });
            }
        }
    }
    assert_eq!(import(&p, &f), Err(Error::Cycle));
    Ok(())
}

#[test]
fn skeleton_cannot_certify_lagged_bh() -> Test {
    let mut p = profile()?;
    let mut f = fixture(&p)?;
    let marks = [
        "", "", "", "o?o", "-?>", "-?>", "o?o", "", "", "", "", "-?>",
    ];
    for ((c, value), mark) in f.cells.iter_mut().zip(RAW_P).zip(marks) {
        c.p_matrix = value;
        c.mark = mark;
    }
    assert_eq!(import(&p, &f), Err(Error::Mark));
    p.stage = Stage::Skeleton;
    f.profile = p.clone();
    assert!(matches!(import(&p, &f), Err(Error::Binding)));

    p.correction = Correction::None;
    f.profile = p.clone();
    f.fdr_method = "none";
    let result = import(&p, &f)?;
    for (cell, raw) in result.cells().iter().zip(&f.cells) {
        assert_eq!(cell.mark.code(), raw.mark);
        if cell.source != cell.target {
            assert_eq!(cell.significance, Significance::RawP(raw.p_matrix));
        }
    }
    Ok(())
}
