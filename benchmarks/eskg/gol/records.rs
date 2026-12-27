//! Two separate fixtures: local clock validation and standard wire records.

use galadril_ontology::export::{PropertyDescription, SymbolDescription};
use galadril_ontology::instance::{self, InstanceBody};
use galadril_ontology::knowledge::{
    ObservationRecord, ProducedAt, RecordedAt, ValidAt,
};
use galadril_ontology::semantic::{Environment, analyze_project};
use galadril_ontology::syntax::parse_source;
use galadril_ontology::validation::Contract;
use galadril_ontology::{
    Declaration, ExternalTypeRegistry, ModuleVersion, SymbolKind, Version,
};
use serde_json::json;

use super::Result;

pub(super) const RECORDED: i64 = 9_007_199_254_740_993;
const PRODUCED: i64 = RECORDED - 1;

pub(super) fn clock_schema() -> Result<(SymbolDescription, Contract)> {
    let source = parse_source("clocks.gol", include_str!("clocks.gol"))?;
    let registry = ExternalTypeRegistry::default();
    let project = analyze_project(&[source], &Environment::new(&registry))?;
    let module =
        ModuleVersion::new("fixture.clocks".parse()?, Version::new(1, 0, 0));
    let owner = module.reference("Timing".parse()?);
    let Some(Declaration::Entity(entity)) = project
        .modules()
        .get(owner.key().ontology())
        .and_then(|m| m.resolve_local(&owner))
    else {
        return Err("missing timing declaration".into());
    };
    let properties = entity
        .fields
        .iter()
        .map(|(name, field)| PropertyDescription {
            name: name.clone(),
            kind: field.kind.clone(),
        })
        .collect();
    let contract = Contract::local_invariants(&project, &owner)?;
    Ok((
        SymbolDescription {
            target: owner.into(),
            kind: SymbolKind::Entity,
            properties,
            value_type: None,
            roles: Vec::new(),
            variants: Default::default(),
        },
        contract,
    ))
}

pub(super) fn clock_body(observed: i64) -> Result<InstanceBody> {
    let body: InstanceBody = serde_json::from_value(json!({"fields": {
        "revision": "1",
        "startMicros": i64::MIN.to_string(),
        "endMicros": i64::MAX.to_string(),
        "observedMicros": observed.to_string(),
        "producedMicros": PRODUCED.to_string(),
        "recordedMicros": RECORDED.to_string(),
        "knownMicros": (RECORDED + 1).to_string()
    }}))?;
    let decoded = serde_json::from_slice(&serde_json::to_vec(&body)?)?;
    if body != decoded {
        return Err("clock wire round trip changed fields".into());
    }
    Ok(decoded)
}

pub(super) fn observation_body() -> Result<InstanceBody> {
    Ok(serde_json::from_value(json!({"fields": {
        "issuer": "fixture.lab", "observationId": "sample-1",
        "qualityId": "length", "procedureId": "measure",
        "unitModule": "fixture.units", "unitVersion": "1.0.0", "unitName": "Meter",
        "numerator": "1", "denominator": "3", "magnitude": "Point",
        "startMicros": i64::MIN.to_string(), "endMicros": i64::MAX.to_string(),
        "producedMicros": PRODUCED.to_string(), "recordedMicros": RECORDED.to_string()
    }}))?)
}

pub(super) fn check_clocks() -> Result<()> {
    let (schema, contract) = clock_schema()?;
    instance::validate(&clock_body(PRODUCED - 1)?, &schema, &contract)?;
    let observation = ObservationRecord::decode(&observation_body()?)?;
    let (validity, produced, recorded) = observation.timing();
    if validity.bounds() != (ValidAt(i64::MIN), ValidAt(i64::MAX))
        || produced != ProducedAt(PRODUCED)
        || recorded != RecordedAt(RECORDED)
    {
        return Err("operational timestamps changed".into());
    }
    Ok(())
}

pub(super) fn revision_body(
    index: u32,
    basis: &str,
    attitude: &str,
    replaces: Option<u32>,
) -> Result<InstanceBody> {
    Ok(serde_json::from_value(json!({"fields": {
        "modelModule": "fixture.model", "modelVersion": "1.0.0", "modelName": "Length",
        "statementId": u64::MAX.to_string(), "revision": index.to_string(),
        "basis": basis, "attitude": attitude, "replaces": replaces.map(|r| r.to_string()),
        "startMicros": i64::MIN.to_string(), "endMicros": i64::MAX.to_string(),
        "producedMicros": PRODUCED.to_string(), "recordedMicros": RECORDED.to_string()
    }}))?)
}
