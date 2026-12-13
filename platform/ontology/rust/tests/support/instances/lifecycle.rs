//! Identity, pin, revision and migration invariants.

use serde_json::json;

use super::fixture::revision;
use crate::instance::{
    DefinitionPin, Instance, InstanceBody, transition, valid_document_id,
    valid_instance_id,
};
use crate::validation::Error;

#[test]
fn rejects_aliases_for_document_and_instance_ids() {
    let id = "a0000000-0000-4000-8000-000000000001";
    let document = id.replace('-', "");
    assert!(valid_instance_id(id));
    assert!(!valid_instance_id("00000000-0000-0000-0000-000000000000"));
    assert!(!valid_instance_id(&id.to_uppercase()));
    assert!(valid_document_id(&document));
    assert!(!valid_document_id(id));
    let unknown = json!({"fields": {}, "smuggled": "secret"});
    assert!(serde_json::from_value::<InstanceBody>(unknown).is_err());
}

#[test]
fn lifecycle_is_monotone_and_migrations_explicit() -> Result<(), Error> {
    let first = revision();
    transition(None, &first, false)?;
    assert!(transition(None, &first, true).is_err());
    let mut next = first.clone();
    for revision in 0..=128 {
        next.revision = revision;
        assert_eq!(
            transition(Some(&first), &next, false).is_ok(),
            revision == 2
        );
    }
    next.revision = 2;
    for change in [
        |v: &mut Instance| v.tenant_id.push('2'),
        |v: &mut Instance| v.workspace_id.push('2'),
        |v: &mut Instance| v.installation_id.push('2'),
        |v: &mut Instance| {
            v.instance_id = "00000000-0000-4000-8000-000000000001".into()
        },
        |v: &mut Instance| v.definition.symbol.push('2'),
        |v: &mut Instance| v.definition.module_version = "2.0.0".into(),
        |v: &mut Instance| v.definition.sha256 = "c".repeat(64),
    ] {
        let mut changed = next.clone();
        change(&mut changed);
        for migrate in [false, true] {
            assert!(transition(Some(&first), &changed, migrate).is_err());
        }
    }
    let mut migrated = next.clone();
    migrated.definition.generation = "d".repeat(32);
    migrated.definition.module_version = "2.0.0".into();
    transition(Some(&first), &migrated, true)?;
    assert!(transition(Some(&first), &migrated, false).is_err());
    next.state = "retired".into();
    transition(Some(&first), &next, false)?;
    let mut third = first.clone();
    third.revision = 3;
    assert!(transition(Some(&next), &third, false).is_err());
    next.body.fields.insert("new".into(), json!(true));
    assert!(transition(Some(&first), &next, false).is_err());
    Ok(())
}

#[test]
fn rejects_partial_or_noncanonical_definition_pins() {
    for change in [
        |p: &mut DefinitionPin| p.symbol.clear(),
        |p: &mut DefinitionPin| p.kind = "view".into(),
        |p: &mut DefinitionPin| p.ontology_id = "bad-id".into(),
        |p: &mut DefinitionPin| p.module_version = "1.0".into(),
        |p: &mut DefinitionPin| p.source_revision = "../other".into(),
        |p: &mut DefinitionPin| p.generation = "A".repeat(32),
        |p: &mut DefinitionPin| p.sha256 = "a".repeat(63),
    ] {
        let mut item = revision();
        change(&mut item.definition);
        assert!(item.definition.target().is_err());
        assert!(transition(None, &item, false).is_err());
    }
}
