//! Test-only generator of matched cohorts and native estimates. Takes no
//! input.
#![forbid(unsafe_code)]
use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::io::{self, Write};

use amarth_graph::{
    CandidateGraph, Domain, Edge, Family, Limits, Revision, Role, Scope,
    Study, Variable, VariableId,
};
use amarth_inference::{
    Error as Refusal, IndependentTarget, Query, Sample, Verified, identify,
    standardize, verify,
};

fn run(
    key: u64,
    counts: &[u32; 8],
    masses: &[u32; 2],
) -> Result<f64, Box<dyn Error>> {
    let scope = Scope::new(1, 1, 1, 1)?;
    let study = Study::new(
        Revision::new(scope, 1, key)?,
        Revision::new(scope, 2, key)?,
    )?;
    let pin = study.revision();
    let axes = [
        VariableId::new(study, 1)?,
        VariableId::new(study, 2)?,
        VariableId::new(study, 3)?,
    ];
    let [a, w, y] = axes;
    let variables = axes
        .into_iter()
        .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
        .collect::<Result<Vec<_>, _>>()?;
    let edges = vec![
        Edge::directed(w, a, pin)?,
        Edge::directed(w, y, pin)?,
        Edge::directed(a, y, pin)?,
    ];
    let graph = CandidateGraph::new(
        study,
        Revision::new(scope, 3, key)?,
        Family::Dag,
        variables,
        edges,
        Limits::default(),
    )?
    .validate()?;
    let query = |level| Query {
        graph: &graph,
        law: study.projection(),
        premises: pin,
        interventions: BTreeMap::from([(a, level)]),
        outcomes: BTreeSet::from([y]),
    };
    let control = identify(&query(0))?;
    let treatment = identify(&query(1))?;
    let Verified::Functional(c) = verify(&query(0), &control)? else {
        return Err("control obstructed".into());
    };
    let Verified::Functional(t) = verify(&query(1), &treatment)? else {
        return Err("treatment obstructed".into());
    };
    let plan = IndependentTarget {
        revision: Revision::new(scope, 4, key)?,
        parents: &[w],
        masses,
        min_arm: 2,
        min_share_bps: 500,
    };
    let sample = Sample {
        revision: study.projection(),
        axes: &axes,
        counts,
    };
    Ok(standardize(&c, &t, plan, sample)?.difference.point)
}

fn main() -> Result<(), Box<dyn Error>> {
    let shifted = [54, 6, 2, 8, 6, 24, 8, 12];
    let mut output = io::stdout().lock();
    for (key, counts, masses) in [
        (1, [75, 25, 25, 75, 25, 75, 75, 25], [3, 1]),
        (2, shifted, [3, 1]),
        (3, shifted, [1, 3]),
        (4, [1, 3, 1, 3, 3, 1, 3, 1], [1, 1]),
        (5, [4, 4, 0, 0, 0, 0, 4, 4], [1, 1]),
    ] {
        let result = run(key, &counts, &masses);
        for n in counts.into_iter().chain(masses) {
            write!(output, "{n},")?;
        }
        match result {
            Ok(effect) => writeln!(output, "{effect}")?,
            Err(e)
                if e.downcast_ref::<Refusal>() ==
                    Some(&Refusal::NoSupport) =>
            {
                writeln!(output, "no_support")?
            },
            Err(e) => return Err(e),
        }
    }
    Ok(())
}
