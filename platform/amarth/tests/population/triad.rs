//! Differential control for the complete registered size-three law.
use std::io::Write;
use std::time::{Duration, Instant};

use li_core::population::PopulationPin;
use li_inference::partitions::{Problem, Search, Status};
use li_inference::registry::{Registered, infer};
use li_storage::ledger::population::handoff::Hypotheses;

use super::Test;

const STATES: [[usize; 3]; 5] =
    [[0, 0, 0], [0, 0, 1], [0, 1, 0], [0, 1, 1], [0, 1, 2]];

/// Emit every occurrence in chain order. Run exhaustive search only on the
/// received, authorized evidence, never on a reconstructed marginal table.
pub(super) fn write_summary(
    source: &Hypotheses,
    prefix: &str,
    digest: blake3::Hash,
    length: usize,
    output: &mut Vec<u8>,
) -> Test {
    let proposal = source.proposal();
    let m = &proposal.manifest;
    let pin = PopulationPin::read(&m.model, m.generation.scope(), 3)?;
    if proposal.candidates != [(0, 1), (0, 2), (1, 2)] ||
        proposal.basis.evidence.len() != 3 ||
        proposal.basis.policy != "triad-v1" ||
        proposal.report.probabilities.len() != 3
    {
        return Err("unavailable triad".into());
    }
    let edges = proposal
        .basis
        .scores
        .iter()
        .map(|s| (s.left, s.right, s.log_potential))
        .collect();
    let problem = Problem {
        size: 3,
        pairs: edges,
        ..Problem::default()
    };
    let start = Instant::now();
    let exact = infer(
        &problem,
        &Registered::new(pin.selection, 3)?,
        Search::Exact { work: 100_000 },
        || start.elapsed() < Duration::from_secs(10),
    )?;
    if exact.status != Status::Exact ||
        exact.omitted_mass_bound != 0. ||
        exact.partitions.len() != STATES.len()
    {
        return Err("incomplete exact control".into());
    }
    let mut draws = String::with_capacity(128);
    for (labels, weight) in source.draws() {
        if weight != 1.0 / 128.0 {
            return Err("changed empirical mass".into());
        }
        let index = STATES
            .iter()
            .position(|v| v.as_slice() == labels)
            .ok_or("invalid partition")?;
        draws.push(char::from(b'0' + u8::try_from(index)?));
    }
    write!(output, "{prefix}\t{digest}\t{draws}\t{length}")?;
    for p in &proposal.report.probabilities {
        write!(output, "\t{p:e}")?;
    }
    for labels in STATES {
        let world = exact
            .partitions
            .iter()
            .find(|p| p.labels == labels)
            .ok_or("missing exact control")?;
        write!(output, "\t{:e}", world.probability)?;
    }
    writeln!(output)?;
    Ok(())
}
