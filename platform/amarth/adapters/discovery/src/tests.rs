//! Locked Tigramite differential vectors. See README for the generator.
use super::*;
use amarth_graph::{Domain, GraphError, Scope};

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
        (x, x, 0, "", 1., 0.),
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

#[test]
fn never_infer_raw_values_from_the_corrected_matrix() -> Test {
    let mut p = profile()?;
    let mut f = fixture(&p)?;
    p.correction = Correction::None;
    assert!(import(&p, &f).is_err());
    f.profile = p.clone();
    assert!(import(&p, &f).is_err());
    f.fdr_method = "none";
    let raw = [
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
    for (c, value) in f.cells.iter_mut().zip(raw) {
        c.p_matrix = value;
    }
    let result = import(&p, &f)?;
    for (c, value) in result.cells().iter().zip(raw) {
        if c.source != c.target {
            assert_eq!(c.significance, Significance::RawP(value));
        }
    }
    Ok(())
}
