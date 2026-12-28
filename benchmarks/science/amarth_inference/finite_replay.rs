//! Replay five-node ID and IDC queries on a fixed binary test panel.
//!
//! The default input contains only counts. The optional orders profile also
//! supplies the provider's proposed fixing sequences for each marginal.
//! Intervention distributions and obstruction controls remain in Python.
#![forbid(unsafe_code)]

mod orders;

use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::io::{self, Read, Write};

use amarth_graph::{
    CandidateGraph, CheckedGraph, Domain, Edge, Family, Limits, Revision,
    Role, Scope, Study, Variable, VariableId,
};
use amarth_inference::{
    ConditionalQuery, ConditionalVerified, Query, Sample, Verified, identify,
    identify_conditional, verify, verify_conditional,
};

type Check<T> = Result<T, Box<dyn Error>>;
type Axes = [VariableId; 5];

fn graph(mask: u32, mut family: Family) -> Check<(CheckedGraph, Axes)> {
    let scope = Scope::new(1, 1, 1, 1)?;
    let revision = u64::from(mask) + 1;
    let pin = Revision::new(scope, 1, revision)?;
    let study = Study::new(pin, Revision::new(scope, 2, revision)?)?;
    let ids = [
        VariableId::new(study, 1)?,
        VariableId::new(study, 2)?,
        VariableId::new(study, 3)?,
        VariableId::new(study, 4)?,
        VariableId::new(study, 5)?,
    ];
    let [b, c, d, x, y] = ids;
    let mut edges = Vec::new();
    for (bit, u, v) in [
        (1_u32, b, x),
        (2, c, x),
        (4, d, x),
        (8, b, y),
        (16, c, y),
        (32, d, y),
        (256, x, y),
    ] {
        if mask & bit != 0 {
            edges.push(Edge::directed(u, v, pin)?);
        }
    }
    for (bit, u, v) in [(64_u32, b, d), (128, c, d), (512, x, y)] {
        if mask & bit != 0 {
            edges.push(Edge::bidirected(u, v, pin)?);
            family = Family::Admg;
        }
    }
    let variables = ids
        .into_iter()
        .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
        .collect::<Result<Vec<_>, _>>()?;
    let checked = CandidateGraph::new(
        study,
        Revision::new(scope, 3, revision)?,
        family,
        variables,
        edges,
        Limits::default(),
    )?
    .validate()?;
    Ok((checked, ids))
}

fn read_counts(reader: &mut impl Read) -> Check<[u32; 32]> {
    let mut counts = [0; 32];
    for count in &mut counts {
        let mut bytes = [0; 2];
        reader.read_exact(&mut bytes)?;
        *count = u32::from(u16::from_le_bytes(bytes));
    }
    if counts.contains(&0) || counts.iter().sum::<u32>() > 35_840 {
        return Err("invalid positive test population".into());
    }
    Ok(counts)
}

fn marginal(q: &Query<'_>, sample: Sample<'_>) -> Check<Option<Vec<f64>>> {
    let proof = identify(q)?;
    match verify(q, &proof)? {
        Verified::Functional(f) => Ok(Some(f.estimate(sample)?)),
        Verified::Obstruction(_) => Ok(None),
    }
}

fn report(
    out: &mut impl Write,
    key: &str,
    result: Option<&[f64]>,
    mass: f64,
) -> Check<()> {
    match result {
        Some([zero, one]) => writeln!(out, "{key}\t{zero}\t{one}\t{mass}")?,
        Some(_) => return Err("binary outcome required".into()),
        None => writeln!(out, "{key}\tobstruction")?,
    }
    Ok(())
}

fn replay(
    out: &mut impl Write,
    prefix: &str,
    q: &Query<'_>,
    c: VariableId,
    sample: Sample<'_>,
) -> Check<()> {
    report(
        out,
        &format!("{prefix}:all"),
        marginal(q, sample)?.as_deref(),
        1.0,
    )?;
    // An IDC exchange can remove C from the fitted joint. Independently
    // verify its intervention distribution even in that case.
    let mut event = q.clone();
    event.outcomes = BTreeSet::from([c]);
    let probabilities = marginal(&event, sample)?
        .ok_or("baseline event probability obstructed")?;
    let [low, high] = probabilities.as_slice() else {
        return Err("binary conditioning variable required".into());
    };
    for (level, mass) in [(0, *low), (1, *high)] {
        let query = ConditionalQuery {
            target: q.clone(),
            observed: BTreeMap::from([(c, level)]),
        };
        let proof = identify_conditional(&query)?;
        let result = match verify_conditional(&query, &proof)? {
            ConditionalVerified::Functional(f) => Some(f.estimate(sample)?),
            ConditionalVerified::Obstruction(_) => None,
        };
        report(out, &format!("{prefix}:{level}"), result.as_deref(), mass)?;
    }
    Ok(())
}

fn main() -> Check<()> {
    let mut input = io::stdin().lock();
    let mut out = io::BufWriter::new(io::stdout().lock());
    let mut args = std::env::args_os().skip(1);
    if let Some(flag) = args.next() {
        if flag != "--orders" || args.next().is_some() {
            return Err("unregistered replay profile".into());
        }
        return orders::run(&mut input, &mut out);
    }
    for mask in 0..1024 {
        let (g, axes) = graph(mask, Family::Dag)?;
        let [_, c, _, x, y] = axes;
        for base in [2, 3] {
            let counts = read_counts(&mut input)?;
            let law = Revision::new(
                g.study().scope(),
                4 + base,
                u64::from(mask) + 1,
            )?;
            let sample = Sample {
                revision: law,
                axes: &axes,
                counts: &counts,
            };
            for level in [0, 1] {
                let q = Query {
                    graph: &g,
                    law,
                    premises: g.study().revision(),
                    interventions: BTreeMap::from([(x, level)]),
                    outcomes: BTreeSet::from([y]),
                };
                replay(
                    &mut out,
                    &format!("{mask}:{base}:{level}"),
                    &q,
                    c,
                    sample,
                )?;
            }
        }
    }
    if input.read(&mut [0])? != 0 {
        return Err("trailing panel data".into());
    }
    out.flush()?;
    Ok(())
}
