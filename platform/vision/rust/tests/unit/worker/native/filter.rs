//! Tests native filters and their admitted input projections.

use std::error::Error;

use serde_json::json;

use super::*;

fn filter(conditions: Value) -> Result<Filter, Box<dyn Error>> {
    let source = Map::from_iter([
        (
            "gol_transfer_symbol_key".to_owned(),
            json!("mail::Document"),
        ),
        ("conditions".to_owned(), conditions),
    ]);
    Ok(Filter::compile(&source)?)
}

fn payload(metadata: &Value, content: &Value) -> Map<String, Value> {
    Map::from_iter([(
        "record".to_owned(),
        json!({
            "raw_payload": {"metadata": {"condition_fields_v1": metadata}, "content": content},
        }),
    )])
}

#[test]
fn filter_matches_exact_python_casefold_and_named_fields()
-> Result<(), Box<dyn Error>> {
    let filter = filter(json!([
        {"field":"recipient","operator":"equals","value":"straße@example.org"},
        {"field":"subject","operator":"contains","value":"ὈΔΥΣΣΕΎΣ"},
        {"field":"body","operator":"starts_with","value":"FFI"},
        {"field":"account","operator":"not_equals","value":"Support"},
    ]))?;
    let matching = json!({
        "recipient": ["STRASSE@example.org"],
        "subject": "Courrier: ὀδυσσεύς",
        "account": "finance",
    });
    let missing_account = json!({
        "recipient": ["STRASSE@example.org"],
        "subject": "Courrier: ὀδυσσεύς",
    });
    assert!(filter.matches(&payload(&matching, &json!("ﬃ: Invoice"))));
    assert!(!filter.matches(&payload(&missing_account, &json!("ﬃ: Invoice"))));
    Ok(())
}

#[test]
fn filter_rejects_mixed_lists_unknown_fields_and_blank_values()
-> Result<(), Box<dyn Error>> {
    let conditions = json!([{"field":"recipient","operator":"equals","value":"billing@example.org"}]);
    let positive = filter(conditions)?;
    assert!(!positive.matches(&payload(
        &json!({"recipient":["BILLING@example.org",42]}),
        &Value::Null,
    )));
    assert!(filter(json!([{"field":"record.tenant_id","operator":"equals","value":"tenant"}])).is_err());
    assert!(
        filter(
            json!([{"field":"account","operator":"equals","value":"\u{001f}"}])
        )
        .is_err()
    );
    assert!(filter(json!([])).is_err());
    let renamed = filter(
        json!([{"field":"station","operator":"equals","value":"Nord"}]),
    )?;
    assert!(
        renamed.matches(&payload(&json!({"station":["nord"]}), &Value::Null))
    );
    assert!(
        !renamed.matches(&payload(&json!({"other":["nord"]}), &Value::Null))
    );
    Ok(())
}

#[test]
fn filter_truncates_code_points_before_casefold_expansion()
-> Result<(), Box<dyn Error>> {
    let positive =
        filter(json!([{"field":"body","operator":"contains","value":"ss"}]))?;
    let prefix = "é".repeat(FILTER_CHARACTER_LIMIT - 1);
    assert!(
        positive.matches(&payload(&Value::Null, &json!(format!("{prefix}ß"))))
    );
    assert!(
        !positive
            .matches(&payload(&Value::Null, &json!(format!("{prefix}éß"))))
    );
    Ok(())
}
