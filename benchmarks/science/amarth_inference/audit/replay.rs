//! Offline test driver only. Print verdicts after invoking the existing
//! verifier.
#![forbid(unsafe_code)]
use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::io::{self, Write};
use std::time::Instant;

use amarth_graph::{
    CandidateGraph, Domain, Edge, Family, Limits, Revision, Role, Scope,
    Study, Variable, VariableId,
};
use amarth_inference::{
    ConditionalQuery, ConditionalVerified, Query, Verified, identify,
    identify_conditional, verify, verify_conditional,
};

fn panel() -> Result<(), Box<dyn Error>> {
    let mut output = io::BufWriter::new(io::stdout().lock());
    let scope = Scope::new(1, 1, 1, 1)?;
    for mask in 0_u32..64 {
        let study = Study::new(
            Revision::new(scope, 1, u64::from(mask) + 1)?,
            Revision::new(scope, 2, 1)?,
        )?;
        let pin = study.revision();
        let ids = [
            VariableId::new(study, 1)?,
            VariableId::new(study, 2)?,
            VariableId::new(study, 3)?,
        ];
        let [a, b, c] = ids;
        let mut edges = Vec::new();
        for (i, (u, v)) in [(a, b), (a, c), (b, c)].into_iter().enumerate() {
            if mask & (1 << i) != 0 {
                edges.push(Edge::directed(u, v, pin)?);
            }
            if mask & (8 << i) != 0 {
                edges.push(Edge::bidirected(u, v, pin)?);
            }
        }
        let variables = ids
            .into_iter()
            .map(|id| Variable::new(id, Domain::Binary, Role::Observed))
            .collect::<Result<Vec<_>, _>>()?;
        let graph = CandidateGraph::new(
            study,
            Revision::new(scope, 3, pin.generation())?,
            Family::Admg,
            variables,
            edges,
            Limits::default(),
        )?
        .validate()?;
        for (i, &action) in ids.iter().enumerate() {
            for (j, &outcome) in
                ids.iter().enumerate().filter(|(_, v)| **v != action)
            {
                let q = Query {
                    graph: &graph,
                    law: study.projection(),
                    premises: pin,
                    interventions: BTreeMap::from([(action, 1)]),
                    outcomes: BTreeSet::from([outcome]),
                };
                let start = Instant::now();
                let proof = identify(&q)?;
                let search = start.elapsed().as_nanos();
                let start = Instant::now();
                let ok =
                    matches!(verify(&q, &proof)?, Verified::Functional(_));
                let check = start.elapsed().as_nanos();
                writeln!(
                    output,
                    "{mask} {i} {j} 0 {} {search} {check}",
                    u8::from(ok)
                )?;
                let &evidence = ids
                    .iter()
                    .find(|&&id| id != action && id != outcome)
                    .ok_or("missing evidence")?;
                let query = ConditionalQuery {
                    target: q,
                    observed: BTreeMap::from([(evidence, 1)]),
                };
                let start = Instant::now();
                let proof = identify_conditional(&query)?;
                let search = start.elapsed().as_nanos();
                let start = Instant::now();
                let ok = matches!(
                    verify_conditional(&query, &proof)?,
                    ConditionalVerified::Functional(_)
                );
                let check = start.elapsed().as_nanos();
                writeln!(
                    output,
                    "{mask} {i} {j} 1 {} {search} {check}",
                    u8::from(ok)
                )?;
            }
        }
    }
    output.flush()?;
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    for _ in 0..6 {
        panel()?;
    }
    Ok(())
}
