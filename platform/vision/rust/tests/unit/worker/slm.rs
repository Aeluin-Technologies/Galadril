//! Tests Scribe routing responses and deterministic fallback policy.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::publication::{Publication, PublicationId};

fn publication(
    model: &Value,
    fallbacks: &Value,
) -> Result<Publication, Box<dyn Error>> {
    let identity = PublicationId::new(
        "tenant",
        "mail",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let graph = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
        "pipeline":[
            {"step":"classify","type":"route","routing":"slm","input_from":["mail"],
             "model":model,"params":{"fallback_models":fallbacks},
             "branches":{"legal":["yes"],"archive":["no"]}},
            {"step":"yes","type":"sink","input_from":["classify"]},
            {"step":"no","type":"sink","input_from":["classify"]}
        ],
    });
    let encoded = serde_json::to_vec(&graph)?;
    Ok(Publication::from_runtime_definition(identity, &encoded)?)
}

fn object(value: Value) -> Result<Map<String, Value>, Box<dyn Error>> {
    match value {
        Value::Object(object) => Ok(object),
        _ => Err("fixture must be a JSON object".into()),
    }
}

#[test]
fn rejects_undeclared_branch_unpinned_fallback_and_changes_to_source()
-> Result<(), Box<dyn Error>> {
    let publication = publication(&json!("primary"), &json!(["backup"]))?;
    let route = publication.step("classify").ok_or("step missing")?;
    let authority = SlmAuthority::compile(route)?;
    let source = object(
        json!({"record":{"storage_path":"s3://lake/tenant/raw/file"},"data":"keep"}),
    )?;
    for decision in [
        json!({"branch":"elsewhere","routing_model":"primary","routing_fallback":false}),
        json!({"branch":"legal","routing_model":"other","routing_fallback":true}),
        json!({"branch":"legal","routing_model":"primary","routing_fallback":true}),
        json!({"branch":"legal","routing_model":"backup","routing_fallback":false}),
        json!({"branch":"legal","routing_model":"primary","routing_fallback":0}),
        json!({"branch":"legal","routing_model":"primary","routing_fallback":false,"record":{}}),
        json!({"branch":"legal","routing_model":"primary","routing_fallback":false,"successor":"no"}),
    ] {
        assert!(
            authority
                .project(route, &source, object(decision)?)
                .is_err()
        );
    }

    let proposal = object(
        json!({"branch":"legal","routing_model":"backup","routing_fallback":true}),
    )?;
    let projected = authority.project(route, &source, proposal)?;
    for field in ["record", "data"] {
        assert_eq!(projected.get(field), source.get(field));
    }
    assert_eq!(projected.get("routing_model"), Some(&json!("backup")));
    assert_eq!(projected.get("branch"), Some(&json!("legal")));
    Ok(())
}

#[test]
fn preserves_unknown_default_and_open_catalog_fallbacks_but_honors_explicit_empty()
-> Result<(), Box<dyn Error>> {
    for (model, fallbacks, selected, fallback, expected) in [
        (
            Value::Null,
            json!(["backup"]),
            "scribe-default",
            false,
            true,
        ),
        (Value::Null, json!(["backup"]), "backup", true, true),
        (Value::Null, json!(["backup"]), "not-listed", true, false),
        (Value::Null, json!([]), "scribe-default", true, false),
        (json!("primary"), Value::Null, "dynamic.backup", true, true),
        (
            json!("primary"),
            Value::Null,
            " https://provider",
            true,
            false,
        ),
    ] {
        let publication = publication(&model, &fallbacks)?;
        let route = publication.step("classify").ok_or("step missing")?;
        let authority = SlmAuthority::compile(route)?;
        let proposal = object(
            json!({"branch":"archive","routing_model":selected,"routing_fallback":fallback}),
        )?;
        assert_eq!(
            authority.project(route, &Map::new(), proposal).is_ok(),
            expected
        );
    }
    Ok(())
}
