//! Offline qualification peer. Public inputs and controlled permissions
//! only. Never expose this test binary as a scientific or IAM service.

mod layout;

use std::collections::BTreeSet;
use std::io::{self, Read};
use std::num::NonZeroU32;
use std::process::ExitCode;

use galadril_ontology::authorization::{Clearance, Computation, Flow};
use galadril_ontology::connection::{Connection, Stage};
use galadril_ontology::knowledge::{
    Dependency, Gate, Identity, ListPosition, ListView, Partition, ResultKind,
    ScientificContract, ScientificInput, ScientificRead, ScientificRoot,
};
use galadril_ontology::shapes::Schema;
use galadril_ontology::{
    Classification, ModuleVersion, Ontology, TypeRef, Version,
};
use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Presentation, SCHEMA};

type Error = Box<dyn std::error::Error>;

fn endpoint(port: &str, kind: &str) -> Result<ScientificContract, Error> {
    let owner =
        ModuleVersion::new("gol.science".parse()?, Version::new(1, 0, 0));
    let body = serde_json::from_value(serde_json::json!({"fields":{
        "contractModule":port,"contractVersion":"1.0.0","contractName":kind,
        "subjectModule":"study.oats","subjectVersion":"1.0.0","subjectName":"GrainContrast",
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
    kind: &str,
    view: &ListView<'_>,
    gate: &Gate<'_>,
    original: Evidence<'_>,
    roots: &[ScientificRoot<'_>],
    proposed: Evidence<'_>,
) -> Result<ResultKind, Error> {
    let source = endpoint("study.producer", kind)?;
    let target = endpoint("study.review", kind)?;
    let read = ScientificRead::check(&source, &target, view)?;
    let partition = gate.control.partition();
    let run = Identity::new(
        "experiment".parse()?,
        source.key().clone(),
        "yates_1931_v1",
    )?;
    let bytes = original.canonical()?;
    let aliases = BTreeSet::new();
    let values = [bytes.as_slice()];
    let payload =
        view.observe(&mut context()?, &aliases, view.requirements(), &values)?;
    let obligation = Sha256::new()
        .chain_update(kind)
        .chain_update(&bytes)
        .finalize();
    let seal =
        Dependency::new(partition, obligation.into(), gate.sink.clone())?;
    let manifest = ScientificInput {
        producer: &source,
        run: &run,
        payload: &payload,
        seal: &seal,
        expected_roots: 72,
        roots,
    };
    let offer = Presentation {
        producer: &source,
        recipient: &target,
        run: &run,
        partition,
        evidence: proposed,
    };
    let mut required = BTreeSet::from([[3; 32], obligation.into()]);
    required.extend(original.roster.iter().copied());
    let mut stages = Vec::new();
    let checked = offer.review(
        &read,
        gate,
        &mut context()?,
        &manifest,
        |stage, obligations| {
            stages.push(stage);
            // 72 distinct input guards, one result guard and one query guard.
            (required.len() == 74 && obligations == &required)
                .then_some(partition)
        },
    )?;
    if stages != [Stage::Read, Stage::Release] ||
        checked.label() != gate.sink ||
        checked.value().input().producer.kind() != source.kind() ||
        !std::ptr::eq(checked.value().input(), &raw const manifest)
    {
        return Err("unreviewed result".into());
    }
    Ok(checked.value().input().producer.kind())
}

fn inspect() -> Result<[ResultKind; 3], Error> {
    let mut raw = Vec::new();
    io::stdin().lock().take(32769).read_to_end(&mut raw)?;
    if raw.len() > 32768 {
        return Err("oversized input".into());
    }
    let request: layout::Offer = serde_json::from_slice(&raw)?;
    let original = layout::reference()?;
    let proposed = request.proposed()?;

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
    let partition = Partition::new([1; 32], [2; 32])?;
    let control = Dependency::new(
        partition,
        [3; 32],
        Flow::new(Classification::Internal),
    )?;
    let sink = Flow::new(Classification::Restricted);
    let route = Connection {
        purpose: "audit".parse()?,
        destination: "laboratory".parse()?,
    };
    let gate = Gate {
        control: &control,
        sink: &sink,
        route: &route,
    };
    let admitted = original.evidence();
    let dependencies = admitted
        .roster
        .iter()
        .map(|id| Dependency::new(partition, *id, sink.clone()))
        .collect::<Result<Vec<_>, _>>()?;
    let roots = admitted
        .roster
        .iter()
        .zip(&dependencies)
        .map(|(&occurrence, dependency)| ScientificRoot {
            occurrence,
            dependency,
        })
        .collect::<Vec<_>>();
    let slot = |kind| {
        review(kind, &view, &gate, admitted, &roots, proposed.evidence())
    };
    Ok([
        slot("Mechanism")?,
        slot("Identification")?,
        slot("Estimate")?,
    ])
}

fn main() -> ExitCode {
    match inspect() {
        Ok([mechanism, identification, estimate]) => {
            println!("{mechanism:?} {identification:?} {estimate:?}");
            ExitCode::SUCCESS
        },
        Err(_) => ExitCode::FAILURE,
    }
}
