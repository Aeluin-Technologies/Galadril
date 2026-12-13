//! Admitted field values, role cardinalities, evidence and predicates.

use std::collections::BTreeMap;

use serde_json::{Value, json};

use super::fixture::revision;
use crate::checked::{Checked, Value as Expr};
use crate::export::{PropertyDescription, RoleDescription, SymbolDescription};
use crate::instance::{
    Assertion, decode_primitive, validate, validate_with_definitions,
};
use crate::validation::{Contract, Error, Limits, Scalar};
use crate::{
    Cardinality, FieldKind, FieldRef, Primitive, Reference, Role, SymbolKind,
    SymbolRef, TypeRef,
};

type Test = Result<(), Box<dyn std::error::Error>>;

fn description(owner: &SymbolRef, kind: SymbolKind) -> SymbolDescription {
    SymbolDescription {
        target: Reference::Symbol(owner.clone()),
        kind,
        value_type: None,
        properties: Vec::new(),
        roles: Vec::new(),
        variants: Default::default(),
    }
}

fn invariants(
    owner: &SymbolRef,
    predicates: &Value,
) -> Result<Contract, Error> {
    let wire = json!({"owner":owner, "predicates":predicates});
    Contract::decode(wire.to_string().as_bytes(), Limits::default())
}

#[test]
fn exact_decimal_keys_and_declared_optional_lists() -> Test {
    let record = revision();
    let owner = record.definition.target()?;
    let contract = invariants(&owner, &json!([]))?;
    let mut schema = description(&owner, SymbolKind::Entity);
    record.definition.check(&schema)?;
    schema.properties.push(PropertyDescription {
        name: "code".parse()?,
        kind: FieldKind::Key(Primitive::U8.into()),
    });
    schema.properties.push(PropertyDescription {
        name: "tags".parse()?,
        kind: FieldKind::Value(TypeRef::Option(Box::new(TypeRef::List {
            element: Box::new(Primitive::Char.into()),
            max_length: 2_u32.try_into()?,
        }))),
    });
    let mut body = record.body;
    assert!(validate(&body, &schema, &contract).is_err());
    let mut keys = std::collections::BTreeSet::new();
    for n in -256..=511 {
        body.fields.insert("code".into(), json!(n.to_string()));
        let result = validate(&body, &schema, &contract);
        assert_eq!(result.is_ok(), (0..=255).contains(&n));
        if let Ok(validated) = result {
            assert!(keys.insert(validated.business_key.ok_or("key missing")?));
        }
    }
    for bad in [
        json!("00"),
        json!("+1"),
        json!("-0"),
        json!(1),
        json!(false),
    ] {
        body.fields.insert("code".into(), bad);
        assert!(validate(&body, &schema, &contract).is_err());
    }
    body.fields.insert("code".into(), json!("7"));
    let key = validate(&body, &schema, &contract)?.business_key;
    body.fields.insert("tags".into(), json!(["é", "字"]));
    assert_eq!(key, validate(&body, &schema, &contract)?.business_key);
    body.fields.insert("tags".into(), json!(["a", "b", "c"]));
    assert!(validate(&body, &schema, &contract).is_err());
    body.fields.insert("tags".into(), json!(["e\u{301}"]));
    assert!(validate(&body, &schema, &contract).is_err());
    Ok(())
}

#[test]
fn relation_requires_unique_typed_roles_and_document_evidence() -> Test {
    let record = revision();
    let target = record.definition.target()?;
    let mut pin = record.definition;
    pin.kind = "relation".into();
    pin.symbol = "Attached".into();
    let owner = pin.target()?;
    let contract = invariants(&owner, &json!([]))?;
    let mut schema = description(&owner, SymbolKind::Relation);
    schema.roles.push(RoleDescription {
        name: "item".parse()?,
        role: Role::new(target.clone(), Cardinality::new(1, Some(2))?),
    });
    schema.properties.push(PropertyDescription {
        name: "source".parse()?,
        kind: FieldKind::Value(TypeRef::Entity(target.clone())),
    });
    pin.check(&schema)?;
    let mut body = record.body;
    let id = record.instance_id;
    body.fields.insert("source".into(), json!(id));
    assert!(validate(&body, &schema, &contract).is_err());
    body.roles
        .insert("item".into(), vec![id.clone(), id.clone()]);
    assert!(validate(&body, &schema, &contract).is_err());
    body.roles.insert("item".into(), vec![id.clone()]);
    let document = "a".repeat(32);
    body.assertions.push(Assertion {
        field: "source".into(),
        document: document.clone(),
    });
    assert!(validate(&body, &schema, &contract).is_err());
    body.documents.push(document);
    let checked = validate(&body, &schema, &contract)?;
    assert_eq!(checked.references.len(), 2);
    assert!(
        checked
            .references
            .iter()
            .all(|r| r.target == target && r.instance_id == id)
    );
    body.roles.insert("other".into(), Vec::new());
    assert!(validate(&body, &schema, &contract).is_err());
    Ok(())
}

#[test]
fn predicates_and_named_values_cannot_use_another_owner() -> Test {
    let record = revision();
    let owner = record.definition.target()?;
    let mut schema = description(&owner, SymbolKind::Entity);
    let name = "enabled".parse::<crate::Name>()?;
    let predicate = Checked {
        ty: Primitive::Bool.into(),
        value: Expr::Field {
            base: None,
            path: vec![FieldRef::new(owner.clone(), name.clone())],
        },
    };
    let contract = invariants(
        &owner,
        &json!([{"name":"test.sample.Enabled","body":predicate}]),
    )?;
    schema.properties.push(PropertyDescription {
        name,
        kind: FieldKind::Value(Primitive::Bool.into()),
    });
    let mut body = record.body;
    body.fields.insert("enabled".into(), json!(false));
    assert_eq!(
        validate(&body, &schema, &contract).err(),
        Some(Error::Violation)
    );
    body.fields.insert("enabled".into(), json!(true));
    validate(&body, &schema, &contract)?;
    let mut other = record.definition;
    other.symbol = "Status".into();
    let status = other.target()?;
    assert!(
        validate(&body, &schema, &invariants(&status, &json!([]))?).is_err()
    );
    assert!(other.check(&schema).is_err());
    schema.properties.push(PropertyDescription {
        name: "status".parse()?,
        kind: FieldKind::Value(TypeRef::Named(status.clone())),
    });
    let mut domain = description(&status, SymbolKind::Enum);
    domain.variants.insert("Ready".parse()?);
    let definitions = BTreeMap::from([(status, domain)]);
    body.fields.insert("status".into(), json!("Pending"));
    assert!(
        validate_with_definitions(&body, &schema, &contract, &definitions)
            .is_err()
    );
    body.fields.insert("status".into(), json!("Ready"));
    validate_with_definitions(&body, &schema, &contract, &definitions)?;
    assert!(validate(&body, &schema, &contract).is_err());
    Ok(())
}

#[test]
fn worker_primitive_decoder_preserves_128_bit_endpoints() {
    assert_eq!(
        decode_primitive(&json!(i128::MIN.to_string()), Primitive::I128),
        Ok(Scalar::I128(i128::MIN))
    );
    assert_eq!(
        decode_primitive(&json!(u128::MAX.to_string()), Primitive::U128),
        Ok(Scalar::U128(u128::MAX))
    );
    assert_eq!(
        decode_primitive(&json!(255), Primitive::U8),
        Ok(Scalar::U8(255))
    );
    assert!(decode_primitive(&json!(256), Primitive::U8).is_err());
    assert!(decode_primitive(&json!(1.0e40), Primitive::F32).is_err());
}
