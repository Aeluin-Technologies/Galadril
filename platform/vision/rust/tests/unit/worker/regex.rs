//! Tests validation and application of scientific regex decisions.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::publication::{Publication, PublicationId};

fn published_regex() -> Result<Publication, Box<dyn Error>> {
    let identity = PublicationId::new(
        "tenant",
        "mail",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    )?;
    let graph = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
        "pipeline":[
            {"step":"classify","type":"route","routing":"regex","input_from":["mail"],
             "params":{"field":"record.metadata.title","pattern":"(?P<case_id>REQ)",
                       "match_branch":"legal","default_branch":"archive"},
             "branches":{"legal":["yes"],"archive":["no"],"other":["unused"]}},
            {"step":"yes","type":"sink","input_from":["classify"]},
            {"step":"no","type":"sink","input_from":["classify"]},
            {"step":"unused","type":"sink","input_from":["classify"]}
        ],
    });
    let encoded = serde_json::to_vec(&graph)?;
    Ok(Publication::from_runtime_definition(identity, &encoded)?)
}

fn original_payload() -> Map<String, Value> {
    Map::from_iter([
        (
            "record".to_owned(),
            json!({
                "storage_path":"s3://lake/tenant/raw/file",
                "metadata":{"title":"Référence REQ"},
                "raw_payload":{"content":"unrelated body text"}
            }),
        ),
        ("data".to_owned(), json!({"evidence":"original"})),
        ("branch".to_owned(), json!("incoming")),
    ])
}

fn object(value: Value) -> Result<Map<String, Value>, Box<dyn Error>> {
    let Value::Object(object) = value else {
        return Err("fixture must be a JSON object".into());
    };
    Ok(object)
}

#[test]
fn rejects_wrong_branch_and_invalid_capture_proposals()
-> Result<(), Box<dyn Error>> {
    let publication = published_regex()?;
    let step = publication.step("classify").ok_or("missing test step")?;
    let route = RegexAuthority::compile(step)?;
    let payload = original_payload();

    for decision in [
        json!({"branch":"undeclared","extractions":{}}),
        json!({"branch":"other","extractions":{}}),
        json!({"branch":"archive","extractions":{"name":"REQ"}}),
        json!({"branch":"legal","extractions":{"name":1}}),
        json!({"branch":"legal","extractions":{"name":[]}}),
        json!({"branch":"legal","extractions":{"bad name":"REQ"}}),
        json!({"branch":"legal","extractions":{"case_id":"secret"}}),
        json!({"branch":"legal","extractions":{"case_id":"unrelated body text"}}),
    ] {
        assert!(route.project(&payload, object(decision)?).is_err());
    }
    let too_many = (0..=32)
        .map(|index| (format!("group_{index}"), Value::Null))
        .collect::<Map<_, _>>();
    let decision = json!({"branch":"legal","extractions":too_many});
    assert!(route.project(&payload, object(decision)?).is_err());
    let unmatched = route.project(
        &payload,
        object(json!({"branch":"archive","extractions":{}}))?,
    )?;
    assert_eq!(unmatched.get("extractions"), Some(&json!({})));
    Ok(())
}

#[test]
fn projection_preserves_evidence_and_allows_exact_unicode_empty_and_null_captures()
-> Result<(), Box<dyn Error>> {
    let publication = published_regex()?;
    let step = publication.step("classify").ok_or("missing test step")?;
    let route = RegexAuthority::compile(step)?;
    let payload = original_payload();
    let proposal = json!({
        "branch":"legal","extractions":{"référence":"Référence","missing":null,"empty":""}
    });
    let projected = route.project(&payload, object(proposal.clone())?)?;
    assert_eq!(projected.get("branch"), proposal.get("branch"));
    assert_eq!(projected.get("extractions"), proposal.get("extractions"));
    for field in ["record", "data"] {
        assert_eq!(projected.get(field), payload.get(field));
    }

    let replacement = json!({
        "branch":"legal","extractions":{},"record":{"storage_path":"s3://lake/tenant/raw/other"},
    });
    assert!(route.project(&payload, object(replacement)?).is_err());
    Ok(())
}
