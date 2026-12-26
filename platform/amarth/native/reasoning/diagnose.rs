//! Single-use, label-free offline worker for the anonymous evidence protocol.
#![forbid(unsafe_code)]
use std::io::{self, Read, Write};

use amarth_graph::{Revision, Scope, Study, VariableId};
use amarth_reasoning::{StateEvidence, rank_states};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut input = String::new();
    io::stdin().take(262145).read_to_string(&mut input)?;
    if input.len() > 262144 {
        return Err("oversized request".into());
    }
    // Handles are local to a single anonymous process with no persisted state.
    let scope = Scope::new(1, 1, 1, 1)?;
    let study =
        Study::new(Revision::new(scope, 1, 1)?, Revision::new(scope, 2, 1)?)?;
    let mut evidence = Vec::new();
    for line in input.lines() {
        let mut fields = line.split_ascii_whitespace();
        let (Some(key), Some(covered), Some(observed), Some(last), None) = (
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
        ) else {
            return Err("invalid row".into());
        };
        if evidence.len() >= 4096 {
            return Err("channel limit".into());
        }
        evidence.push(StateEvidence {
            variable: VariableId::new(study, key.parse()?)?,
            covered: covered.parse()?,
            observed: observed.parse()?,
            last_change: last.parse()?,
        });
    }
    let mut out = io::stdout().lock();
    for id in rank_states(study, &evidence)? {
        writeln!(out, "{}", id.key())?;
    }
    Ok(())
}
