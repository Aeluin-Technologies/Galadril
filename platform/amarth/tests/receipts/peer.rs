//! Offline qualification peer. Public inputs and controlled permissions
//! only. Never expose this test binary as a scientific or IAM service.

mod anchor;
mod finite;
mod layout;
#[cfg(test)]
mod tests;

use std::collections::BTreeSet;
use std::io::{self, Read};
use std::num::NonZeroU32;

use eskg_science::{Dossier, Guards, Obligation, Slot};
pub use finite::review_finite;
use galadril_ontology::authorization::{Clearance, Computation, Flow};
use galadril_ontology::connection::{Connection, Stage};
use galadril_ontology::knowledge::{
    Identity, ListPosition, ListView, Partition, ResultKind,
    ScientificContract, ScientificInput, ScientificRead, ScientificRoot,
};
use galadril_ontology::shapes::Schema;
use galadril_ontology::{
    Classification, ModuleVersion, Ontology, TypeRef, Version,
};
use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Presentation, SCHEMA};

type Error = Box<dyn std::error::Error>;

/// A checked grant reached the read boundary and no release was attempted.
/// A setup error or a malformed obligation set must not pass a negative probe.
#[derive(Debug)]
struct ReadRefusal;

impl std::fmt::Display for ReadRefusal {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str("scientific presentation rejected during read")
    }
}

impl std::error::Error for ReadRefusal {}

struct Study {
    subject: (&'static str, &'static str),
    run: &'static str,
    count: u32,
    partition: Partition,
    control: [u8; 32],
    kinds: &'static [&'static str],
    classification: Classification,
    seal_override: Option<[u8; 32]>,
}

fn endpoint(
    study: &Study,
    port: &str,
    kind: &str,
) -> Result<ScientificContract, Error> {
    let owner =
        ModuleVersion::new("gol.science".parse()?, Version::new(1, 0, 0));
    let body = serde_json::from_value(serde_json::json!({"fields":{
        "contractModule":port,"contractVersion":"1.0.0","contractName":kind,
        "subjectModule":study.subject.0,"subjectVersion":"1.0.0","subjectName":study.subject.1,
        "payloadModule":"study.evidence","payloadVersion":"1.0.0","payloadName":"Receipt",
        "kind":kind
    }}))?;
    Ok(ScientificContract::decode(
        &owner.reference("ResultContract".parse()?),
        &body,
    )?)
}

fn context() -> Result<Computation, Error> {
    Ok(Computation::from_inputs(
        Clearance::new(Classification::Restricted),
        Flow::new(Classification::Public),
    )?)
}

/// Each slot uses a separate run and obligation for the same underlying
/// study. The host resolves all authority handles independently of stdin.
fn review(
    study: &Study,
    kind: &str,
    view: &ListView<'_>,
    guards: &Guards<'_>,
    original: Evidence<'_>,
    roots: &[ScientificRoot<'_>],
    proposed: Evidence<'_>,
) -> Result<Slot, Error> {
    let source = endpoint(study, "study.producer", kind)?;
    let target = endpoint(study, "study.review", kind)?;
    let read = ScientificRead::check(&source, &target, view)?;
    let partition = guards.control.handle().partition();
    let run =
        Identity::new("experiment".parse()?, source.key().clone(), study.run)?;
    let bytes = original.canonical()?;
    let aliases = BTreeSet::new();
    let values = [bytes.as_slice()];
    let payload =
        view.observe(&mut context()?, &aliases, view.requirements(), &values)?;
    let obligation = study.seal_override.unwrap_or_else(|| {
        Sha256::new()
            .chain_update(kind)
            .chain_update(&bytes)
            .finalize()
            .into()
    });
    let seal = Obligation::new(partition, obligation, guards.sink.clone())?;
    let manifest = ScientificInput {
        producer: &source,
        run: &run,
        payload: &payload,
        seal: seal.handle(),
        expected_roots: study.count,
        roots,
    };
    let offer = Presentation {
        producer: &source,
        recipient: &target,
        run: &run,
        partition,
        evidence: proposed,
    };
    let mut required = BTreeSet::from([study.control, obligation]);
    required.extend(original.roster.iter().copied());
    let mut stages = Vec::new();
    let checked = Slot::review(
        &offer,
        &read,
        guards,
        &seal,
        &mut context()?,
        &manifest,
        |stage, obligations| {
            // Distinct input guards plus the result and query guards.
            let valid =
                required.len() == roots.len() + 2 && obligations == &required;
            stages.push((stage, valid));
            valid.then_some(partition)
        },
    );
    if checked.is_err() && stages == [(Stage::Read, true)] {
        return Err(Box::new(ReadRefusal));
    }
    let checked = checked?;
    if stages != [(Stage::Read, true), (Stage::Release, true)] ||
        checked.kind() != source.kind()
    {
        return Err("unreviewed result".into());
    }
    Ok(checked)
}

fn slots(
    study: &Study,
    admitted: Evidence<'_>,
    proposed: Evidence<'_>,
) -> Result<Vec<Slot>, Error> {
    let schema = Schema::compile(SCHEMA)?;
    let module = Ontology::new(schema.module().clone());
    let ty = TypeRef::List {
        element: Box::new(TypeRef::Named(
            schema.module().reference("Receipt".parse()?),
        )),
        max_length: NonZeroU32::MIN,
    };
    let view =
        ListView::check(&schema, &module, &ty, &ty, ListPosition::Read)?;
    let partition = study.partition;
    let input_flow = Flow::new(Classification::Confidential);
    let control =
        Obligation::new(partition, study.control, input_flow.clone())?;
    let sink = Flow::new(study.classification);
    let route = Connection {
        purpose: "audit".parse()?,
        destination: "laboratory".parse()?,
    };
    let dependencies = admitted
        .roster
        .iter()
        .map(|id| Obligation::new(partition, *id, input_flow.clone()))
        .collect::<Result<Vec<_>, _>>()?;
    let guards = Guards {
        control: &control,
        roots: &dependencies,
        sink: &sink,
        route: &route,
    };
    let roots = admitted
        .roster
        .iter()
        .zip(&dependencies)
        .map(|(&occurrence, dependency)| ScientificRoot {
            occurrence,
            dependency: dependency.handle(),
        })
        .collect::<Vec<_>>();
    study
        .kinds
        .iter()
        .map(|kind| {
            review(study, kind, &view, &guards, admitted, &roots, proposed)
        })
        .collect()
}

fn inspect(
    study: &Study,
    admitted: Evidence<'_>,
    proposed: Evidence<'_>,
) -> Result<Vec<ResultKind>, Error> {
    Ok(slots(study, admitted, proposed)?
        .iter()
        .map(Slot::kind)
        .collect())
}

/// Read a bounded untrusted request against the independent trial manifest.
///
/// # Errors
/// Refuses any unsupported study, input, scientific role or obligation set.
pub fn run() -> Result<Vec<ResultKind>, Error> {
    let mut raw = Vec::new();
    io::stdin().lock().take(32769).read_to_end(&mut raw)?;
    if raw.len() > 32768 {
        return Err("oversized input".into());
    }
    // The test supervisor chooses the manifest. No selector travels in stdin.
    let args: Vec<_> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [cut] => return anchor::inspect_cut(cut, &raw),
        [] => {},
        _ => return Err("unknown study".into()),
    }
    let request: layout::Offer = serde_json::from_slice(&raw)?;
    let original = layout::reference()?;
    let proposed = request.proposed()?;
    let study = Study {
        subject: ("study.oats", "GrainContrast"),
        run: "yates_1931_v1",
        count: 72,
        partition: Partition::new([1; 32], [2; 32])?,
        control: [3; 32],
        classification: Classification::Restricted,
        seal_override: None,
        kinds: &["Mechanism", "Identification", "Estimate"],
    };
    inspect(&study, original.evidence(), proposed.evidence())
}

fn paired(
    study: &Study,
    input: Evidence<'_>,
    proposed: Evidence<'_>,
) -> Result<Dossier, Error> {
    let checked = slots(study, input, proposed)?;
    let triple = checked.try_into().map_err(|_| "missing approval")?;
    Ok(Dossier::checked(input, triple)?)
}

fn trial(input: Evidence<'_>, run: &'static str) -> Result<Study, Error> {
    let partition = Partition::new(
        Sha256::digest(b"tenant0").into(),
        Sha256::digest(input.canonical()?).into(),
    )?;
    Ok(Study {
        subject: ("study.oats", "GrainContrast"),
        run,
        count: 72,
        partition,
        classification: Classification::Restricted,
        seal_override: None,
        control: Sha256::new()
            .chain_update(b"paired.trial/tenant0/audit/laboratory/")
            .chain_update(run)
            .finalize()
            .into(),
        kinds: &["Mechanism", "Identification", "Estimate"],
    })
}

/// Authenticate two fixed replays for the private storage test. Only the
/// first is historical. The second is a simulated measurement correction.
///
/// # Errors
/// Rejects changes to either replay or any failed scientific read.
pub fn revisions() -> Result<(Dossier, Dossier), Error> {
    inspect_pair(None)
}

/// Verify the two fresh provider outputs against independent sealed bytes.
///
/// # Errors
/// Rejects missing or extra records and any change to a reviewed archive.
pub fn verified_replays(raw: &[u8]) -> Result<(Dossier, Dossier), Error> {
    if raw.len() > 32768 {
        return Err("oversized replay".into());
    }
    let body = raw.strip_suffix(b"\n").ok_or("missing terminator")?;
    let mut records = body.split(|byte| *byte == b'\n');
    let first = records.next().ok_or("missing offer")?;
    let second = records.next().ok_or("missing simulation")?;
    if records.next().is_some() {
        return Err("unexpected record".into());
    }
    let offer: layout::Offer = serde_json::from_slice(first)?;
    inspect_pair(Some((offer.proposed()?.evidence(), second)))
}

fn inspect_pair(
    fresh: Option<(Evidence<'_>, &[u8])>,
) -> Result<(Dossier, Dossier), Error> {
    let original = layout::reference()?;
    let (source, archive) = layout::simulated()?;
    let changed = layout::parse(source.as_bytes(), archive)?;
    let historical = trial(original.evidence(), "yates_1931_v1")?;
    let synthetic = trial(changed.evidence(), "simulated_1")?;
    let (observed, simulated) =
        fresh.unwrap_or((original.evidence(), archive));
    Ok((
        paired(&historical, original.evidence(), observed)?,
        paired(
            &synthetic,
            changed.evidence(),
            Evidence {
                archive: simulated,
                ..changed.evidence()
            },
        )?,
    ))
}
