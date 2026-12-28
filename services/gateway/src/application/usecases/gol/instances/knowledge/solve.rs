//! Translate admitted observations to GOL atoms. GOL owns every inference,
//! incremental edit, epistemic decision and independent certificate replay.

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::{Clearance, Computation, Flow};
use galadril_ontology::certification::{Certified, Guard, Pin, Request};
use galadril_ontology::connection::{Connection, Stage};
use galadril_ontology::deduction::{Atom, Reference, Scope, Snapshot};
use galadril_ontology::instance::Instance;
use galadril_ontology::knowledge::Status;
use galadril_ontology::rules::{Polarity, Program};
use serde::Deserialize;

use super::Question;
use super::custody::{History, Receipt, hash};

pub(super) struct Admission {
    pub program: Program,
    pub archive: [u8; 32],
    pub clearance: Clearance,
    pub flow: Flow,
}

/// A fresh decision for all revisions, even after an empty evaluation.
#[async_trait::async_trait]
pub(super) trait Gate: Sync {
    async fn recheck(&self, expected: &Admission) -> Result<()>;
    async fn persist(
        &self,
        expected: &Admission,
        receipt: &mut Receipt,
    ) -> Result<()>;
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Observation {
    predicate: String,
    arguments: Vec<String>,
    refuted: bool,
}

fn atom(
    program: &Program,
    name: &str,
    values: &[String],
    polarity: Polarity,
) -> Result<Atom> {
    ensure!(
        name.len() <= 64 && (1..=8).contains(&values.len()),
        "Invalid observation"
    );
    let arguments = values.iter().map(String::as_str).collect::<Vec<_>>();
    Ok(program.atom(name, &arguments, polarity)?)
}

pub(super) fn inputs(row: &Instance, program: &Program) -> Result<Vec<Atom>> {
    let source = row
        .body
        .fields
        .get("observations")
        .and_then(serde_json::Value::as_str)
        .context("Missing observations")?;
    ensure!(source.len() <= 65_536, "Oversized observation partition");
    let observations: Vec<Observation> = serde_json::from_str(source)?;
    ensure!(
        observations.len() <= 4096,
        "Oversized observation partition"
    );
    let facts = observations
        .iter()
        .map(|observation| {
            let polarity = if observation.refuted {
                Polarity::Refute
            } else {
                Polarity::Support
            };
            atom(
                program,
                &observation.predicate,
                &observation.arguments,
                polarity,
            )
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(facts)
}

pub(super) fn snapshot(row: &Instance, program: &Program) -> Result<Snapshot> {
    let facts = inputs(row, program)?;
    let tenant = hash(b"galadril.knowledge.tenant.v1\0", &row.tenant_id)?;
    let scope = Scope::new(tenant, program.digest()?, row.revision)?;
    Ok(program.snapshot(scope, &facts)?)
}

#[derive(Clone, Copy)]
enum Mode<'a> {
    Evaluate,
    Recover(&'a Receipt),
    Revise(&'a Certified),
}

struct Evaluation<'a> {
    input: &'a Admission,
    gate: &'a dyn Gate,
    history: &'a History,
    flow: &'a Flow,
    audience: super::Audience,
}

impl Evaluation<'_> {
    async fn run(
        &self,
        context: &mut Computation,
        row: &Instance,
        mode: Mode<'_>,
    ) -> Result<Certified> {
        let snapshot = snapshot(row, &self.input.program)?;
        let pin = Pin::new(
            self.history.selector.collection,
            self.input.archive,
            hash(b"galadril.knowledge.revision.v1\0", row)?,
        )?;
        let (destination, purpose) = self.audience.channel();
        let guard = Guard {
            pin,
            snapshot: &snapshot,
            partition: &self.input.flow,
            program: &self.input.flow,
            control: self.flow,
            sink: self.flow,
            connection: &Connection {
                destination: destination.parse()?,
                purpose: purpose.parse()?,
            },
        };
        let expected = pin.commitment(&snapshot);
        let previous = match &mode {
            Mode::Revise(old) => Some(old.history()),
            Mode::Recover(receipt) => Some(receipt.commitment()?),
            Mode::Evaluate => None,
        };
        // The read decision was made on this exact partition before any
        // decoding. A release must independently re-open the active authority.
        let authorize = |stage, request: Request| async move {
            if request.pin() != pin ||
                request.snapshot() != expected ||
                request.previous() != previous
            {
                return None;
            }
            if stage == Stage::Release {
                self.gate.recheck(self.input).await.ok()?;
            }
            Some(request.commitment())
        };
        Ok(match mode {
            Mode::Evaluate => {
                guard.evaluate_async(context, &Reference, authorize).await?
            },
            Mode::Recover(receipt) => {
                guard
                    .recover_async(
                        context,
                        &receipt.bytes()?,
                        previous.context("Missing custody")?,
                        authorize,
                    )
                    .await?
            },
            Mode::Revise(old) => {
                guard.revise_async(context, old, authorize).await?
            },
        })
    }
}

pub(super) async fn solve(
    input: &Admission,
    gate: &dyn Gate,
    history: &History,
    question: &Question,
) -> Result<(&'static str, Receipt)> {
    let mut context =
        Computation::from_inputs(input.clearance.clone(), input.flow.clone())?;
    if let Some(record) = &history.previous {
        context.observe(&record.flow)?;
    }
    let flow = context.current_label()?.clone();
    let evaluation = Evaluation {
        input,
        gate,
        history,
        flow: &flow,
        audience: question.audience,
    };
    let (head, earlier) =
        history.rows.split_last().context("Missing history")?;
    let certified =
        match (&history.previous, question.previous_proof.is_some()) {
            (Some(record), true) => {
                let prior = earlier.last().context("Missing predecessor")?;
                let old = evaluation
                    .run(&mut context, prior, Mode::Recover(record))
                    .await?;
                evaluation
                    .run(&mut context, head, Mode::Revise(&old))
                    .await?
            },
            (Some(record), false) => {
                evaluation
                    .run(&mut context, head, Mode::Recover(record))
                    .await?
            },
            (None, false) => {
                evaluation.run(&mut context, head, Mode::Evaluate).await?
            },
            (None, true) => anyhow::bail!("Incomplete evidence"),
        };
    let has = |polarity| -> Result<bool> {
        let tuple = atom(
            &input.program,
            &question.predicate,
            &question.arguments,
            polarity,
        )?;
        Ok(certified.model().contains(tuple))
    };
    let status =
        Status::from_bits(has(Polarity::Support)?, has(Polarity::Refute)?);
    let status = match status {
        Status::Supported => "supported",
        Status::Refuted => "refuted",
        Status::Conflicting => "conflicting",
        Status::Unknown => "unknown",
    };
    Ok((status, history.receipt(&certified)?))
}
