//! Tests native routing and output constraints.

use std::error::Error;

use serde_json::json;

use super::*;

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn published_route(
    strategy: &str,
    parameters: &Value,
) -> Result<Publication, Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let document = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
        "pipeline":[
            {"step":"classify","type":"route","routing":strategy,"input_from":["mail"],
             "params":parameters,"branches":{"match":["yes"],"other":["no"]}},
            {"step":"yes","type":"sink","input_from":["classify"]},
            {"step":"no","type":"sink","input_from":["classify"]}
        ],
    });
    let encoded = serde_json::to_vec(&document)?;
    Ok(Publication::from_runtime_definition(identity, &encoded)?)
}

fn payload(text: &str) -> Result<Map<String, Value>, serde_json::Error> {
    serde_json::from_str(text)
}

#[tokio::test]
async fn metadata_routes_distinguish_types_and_missing_from_null()
-> Result<(), Box<dyn Error>> {
    let parameters = json!({
        "conditions":{"record.enabled":true,"record.nullable":null,"record.priority":1},
        "match_branch":"match","default_branch":"other",
        "gol_transfer_symbol_key":"mail::Document"
    });
    let route = published_route("metadata", &parameters)?;
    let binding = NativeBinding::compile(&route, "classify")?;

    for (input, expected) in [
        (
            r#"{"record":{"enabled":true,"nullable":null,"priority":1},"branch":"injected","data":"keep"}"#,
            "match",
        ),
        (
            r#"{"record":{"enabled":true,"nullable":null,"priority":1.0}}"#,
            "other",
        ),
        (
            r#"{"record":{"enabled":1,"nullable":null,"priority":1}}"#,
            "other",
        ),
        (r#"{"record":{"enabled":true,"priority":1}}"#, "other"),
        (
            r#"{"record":[{"enabled":true,"nullable":null,"priority":1}]}"#,
            "other",
        ),
    ] {
        let input = payload(input)?;
        let output = binding.execute(&input).await?;
        assert_eq!(output.get("branch"), Some(&json!(expected)));
        assert_eq!(output.get("data"), input.get("data"));
        assert_eq!(output.get("record"), input.get("record"));
    }

    Ok(())
}

#[tokio::test]
async fn metadata_routes_compare_large_integers_and_signed_zero_exactly()
-> Result<(), Box<dyn Error>> {
    let large: Value = serde_json::from_str(
        r#"{
        "conditions":{"size":18446744073709551616,"zero":-0},
        "match_branch":"match","default_branch":"other"
    }"#,
    )?;
    let route = published_route("metadata", &large)?;
    let binding = NativeBinding::compile(&route, "classify")?;

    for (input, expected) in [
        (r#"{"size":18446744073709551616,"zero":0}"#, "match"),
        (r#"{"size":18446744073709551617,"zero":0}"#, "other"),
        (r#"{"size":18446744073709551616.0,"zero":0}"#, "other"),
        (r#"{"size":18446744073709551616,"zero":0.0}"#, "other"),
    ] {
        let output = binding.execute(&payload(input)?).await?;
        assert_eq!(output.get("branch"), Some(&json!(expected)));
    }

    let route = published_route(
        "metadata",
        &json!({
            "conditions":{"score":1.0},"match_branch":"match","default_branch":"other"
        }),
    )?;
    let binding = NativeBinding::compile(&route, "classify")?;
    let output = binding.execute(&payload(r#"{"score":1e0}"#)?).await?;
    assert_eq!(output.get("branch"), Some(&json!("match")));

    Ok(())
}

#[test]
fn registry_rejects_conditions_as_a_published_route() {
    assert!(published_route("conditions", &json!({
        "conditions":[{"field":"subject","operator":"contains","value":"invoice"}]
    })).is_err());
}

#[test]
fn route_validation_rejects_non_scalars_invalid_labels_and_unsupported_strategies()
-> Result<(), Box<dyn Error>> {
    for parameters in [
        json!({"conditions":{"a":{}},"match_branch":"match","default_branch":"other"}),
        json!({"conditions":{"a":1},"match_branch":"undeclared","default_branch":"other"}),
        json!({"conditions":{},"match_branch":"match","default_branch":"other"}),
    ] {
        let route = published_route("metadata", &parameters)?;
        assert!(NativeBinding::compile(&route, "classify").is_err());
    }
    for strategy in ["regex", "slm"] {
        let route = published_route(strategy, &json!({}))?;
        assert!(matches!(
            NativeBinding::compile(&route, "classify"),
            Err(WorkerServiceError::UnsupportedStep)
        ));
    }
    Ok(())
}
