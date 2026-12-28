//! Private synthetic comparison of the pinned GOL ground solver and reviser.
//! Nominal fixture bindings carry no host authority or production evidence.

use std::collections::BTreeMap;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use galadril_ontology::certification::{self, Pin};
use galadril_ontology::deduction::{
    self, Atom, Engine, Model, Reference, Scope, Snapshot,
};
use galadril_ontology::rules::{Polarity, Program};

mod corpus;
#[cfg(test)]
mod history;
#[cfg(test)]
mod tests;

const TENANT: [u8; 32] = [1; 32];
const PATHS: &str = "
    domain Node = A | B | C | D;
    input Edge(Node, Node);
    output Reach(Node, Node);
    rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
    rule step: Reach(?x, ?z) :- Reach(?x, ?y), Edge(?y, ?z);
    rule negative: !Reach(?x, ?y) :- !Edge(?x, ?y);
";

#[cfg(test)]
const DIRECT: &str = "
    domain Node = A | B | C | D;
    input Edge(Node, Node);
    output Reach(Node, Node);
    rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
    rule negative: !Reach(?x, ?y) :- !Edge(?x, ?y);
";

const HISTORIES: u32 = 10_000;
const STEPS: u32 = 8;

fn pin() -> Result<Pin> {
    Ok(Pin::new([2; 32], [3; 32], [4; 32])?)
}

fn edge(program: &Program, from: &str, to: &str) -> Result<Atom> {
    Ok(program.atom("Edge", &[from, to], Polarity::Support)?)
}

fn snapshot(
    program: &Program,
    revision: u64,
    facts: &[Atom],
) -> Result<Snapshot> {
    let scope = Scope::new(TENANT, program.digest()?, revision)?;
    Ok(program.snapshot(scope, facts)?)
}

fn cold(input: &Snapshot) -> Result<Model> {
    Ok(deduction::verify(input, &Reference.derive(input)?)?)
}

struct Trial {
    model: Model,
    bytes: Vec<u8>,
}

struct Timing {
    reference: Duration,
    revise: Duration,
}

fn timed(action: impl FnOnce() -> Result<Model>) -> Result<(Model, Duration)> {
    let started = Instant::now();
    let result = action()?;
    Ok((result, started.elapsed()))
}

impl Trial {
    fn new(program: &Program) -> Result<Self> {
        let model = cold(&snapshot(program, 1, &[])?)?;
        let bytes = certification::encode(pin()?, &model)?;
        let trial = Self { model, bytes };
        trial.recover()?;
        Ok(trial)
    }

    fn recover(&self) -> Result<Model> {
        Ok(certification::verify(
            pin()?,
            self.model.snapshot(),
            &self.bytes,
        )?)
    }

    fn advance(
        &mut self,
        program: &Program,
        facts: &[Atom],
        revise_first: bool,
    ) -> Result<Timing> {
        let revision = self
            .model
            .scope()
            .revision()
            .checked_add(1)
            .context("revision overflow")?;
        let next = snapshot(program, revision, facts)?;
        let evaluate = || cold(&next);
        let update = || Ok(self.model.revise(&next)?);
        let ((expected, reference), (actual, revise)) = if revise_first {
            let revised = timed(update)?;
            (timed(evaluate)?, revised)
        } else {
            (timed(evaluate)?, timed(update)?)
        };

        ensure!(actual.scope() == next.scope(), "revision scope mismatch");
        ensure!(
            actual.atoms() == expected.atoms(),
            "signed closure mismatch"
        );
        ensure!(
            actual.supports() == expected.supports(),
            "grounding mismatch"
        );

        let bytes = certification::encode(pin()?, &actual)?;
        ensure!(
            bytes == certification::encode(pin()?, &expected)?,
            "canonical witness mismatch"
        );
        let replay = certification::verify(pin()?, &next, &bytes)?;
        ensure!(
            replay.atoms() == actual.atoms() &&
                replay.supports() == actual.supports(),
            "certificate replay mismatch"
        );
        self.model = actual;
        self.bytes = bytes;
        Ok(Timing { reference, revise })
    }
}

/// Fourteen independent edges leave two positions for the controlled path.
/// An odd multiplier is invertible modulo 2^14, hence every seed has a
/// distinct first observation set, even when subsequent states coincide.
fn population(program: &Program, seed: u32) -> Result<Vec<Atom>> {
    let mask = seed.checked_mul(7919).context("seed overflow")? % 16_384;
    let keys = program
        .tuples()
        .filter(|(_, tuple)| {
            tuple.predicate() == "Edge" &&
                tuple.polarity() == Polarity::Support
        })
        .map(|(key, _)| key);
    let ab = edge(program, "A", "B")?;
    let bd = edge(program, "B", "D")?;
    let mut selected = Vec::new();
    let mut remaining = mask;
    ensure!(
        program.domain("Node").is_some_and(|nodes| nodes.len() == 4),
        "unexpected dictionary"
    );
    for key in keys.filter(|&key| key != ab && key != bd) {
        if remaining & 1 != 0 {
            selected.push(key);
        }
        remaining >>= 1;
    }
    ensure!(remaining == 0, "missing dictionary edge");
    Ok(selected)
}

#[derive(Default)]
struct Report {
    histories: u32,
    transitions: u32,
    restarts: u32,
    samples: BTreeMap<&'static str, Vec<Timing>>,
}

fn history(
    program: &Program,
    seed: u32,
    report: &mut Report,
    export: bool,
) -> Result<()> {
    let mut trial = Trial::new(program)?;
    let population = population(program, seed)?;
    let ab = edge(program, "A", "B")?;
    let bd = edge(program, "B", "D")?;
    let opposing = program.atom("Edge", &["A", "D"], Polarity::Refute)?;
    let mut step = 0;
    let mut advance = |trial: &mut Trial,
                       operation: &'static str,
                       background: &[Atom],
                       active: &[Atom]|
     -> Result<()> {
        let facts: Vec<_> = background.iter().chain(active).copied().collect();
        let timing = trial
            .advance(program, &facts, (seed + step) % 2 == 1)
            .with_context(|| format!("prefix {} ({operation})", step + 1))?;
        if export {
            let row = corpus::masks(program, &trial.model)?;
            println!(
                "{seed},{},{},{},{},{},{}",
                step + 1,
                row.edge,
                row.opposed,
                row.reach,
                row.refuted,
                row.extensions
            );
        }
        report.samples.entry(operation).or_default().push(timing);
        step += 1;
        report.transitions += 1;
        Ok(())
    };

    advance(&mut trial, "population", &population, &[])?;
    advance(&mut trial, "insert", &population, &[ab])?;
    advance(&mut trial, "correct", &population, &[bd])?;
    advance(&mut trial, "contradict", &population, &[ab, bd, opposing])?;

    // Drop the solver state. Only the canonical envelope and a separately
    // reconstructed snapshot are available to the verifier at this boundary.
    let bytes = trial.bytes;
    drop(trial.model);
    let mut evidence = population.clone();
    evidence.extend([ab, bd, opposing]);
    evidence.reverse();
    let restored = certification::verify(
        pin()?,
        &snapshot(program, 5, &evidence)?,
        &bytes,
    )?;
    let mut trial = Trial {
        model: restored,
        bytes,
    };
    report.restarts += 1;

    advance(&mut trial, "unchanged", &population, &[ab, bd, opposing])?;
    advance(&mut trial, "retract_source", &[], &[ab, bd])?;
    advance(&mut trial, "delete", &[], &[bd])?;
    advance(&mut trial, "clear", &[], &[])?;
    ensure!(
        step == STEPS && trial.model.atoms().is_empty(),
        "incomplete history"
    );
    report.histories += 1;
    Ok(())
}

fn run(export: bool) -> Result<Report> {
    let program = Program::compile(PATHS)?;
    let mut report = Report::default();
    for seed in 0..HISTORIES {
        history(&program, seed, &mut report, export)
            .with_context(|| format!("seed {seed}"))?;
    }
    Ok(report)
}

fn main() -> Result<()> {
    let mut args = std::env::args_os().skip(1);
    if let Some(flag) = args.next() {
        ensure!(
            flag == "--corpus" && args.next().is_none(),
            "expected --corpus"
        );
        println!("seed,step,edge,opposed,reach,refuted,extensions");
        run(true)?;
        return Ok(());
    }
    let report = run(false)?;
    println!("seed,operation,reference_verify_ns,revise_ns");
    for (operation, samples) in report.samples {
        for (seed, timing) in samples.iter().enumerate() {
            println!(
                "{seed},{operation},{},{}",
                timing.reference.as_nanos(),
                timing.revise.as_nanos()
            );
        }
    }
    Ok(())
}
