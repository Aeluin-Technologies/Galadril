//! Materialize a signed result as typed GOL row proposals. The receiving
//! block still validates every row against its authorized input projection.
mod tables;

use anyhow::{Context, Result, ensure};
use serde_json::{Map, Value};

fn trajectory<'a>(
    value: &'a Value,
    path: Option<&str>,
) -> Result<&'a [Value]> {
    let points = if let Some(channel) = path {
        let probability = channel
            .strip_prefix('q')
            .context("Expected quantile")?
            .parse::<f64>()?;
        value
            .get("quantiles")
            .and_then(Value::as_array)
            .and_then(|curves| {
                curves.iter().find(|curve| {
                    curve
                        .get("probability")
                        .and_then(Value::as_f64)
                        .is_some_and(|p| p.to_bits() == probability.to_bits())
                })
            })
            .and_then(|curve| curve.get("values"))
    } else {
        value.get("point")
    };
    let values = points
        .and_then(Value::as_array)
        .context("Missing forecast")?;
    ensure!(
        (1..=512).contains(&values.len()) &&
            values.iter().all(Value::is_number),
        "Invalid forecast"
    );
    Ok(values)
}

fn finding_rows(report: &Value, fields: &[String]) -> Result<Vec<Value>> {
    let findings = report
        .pointer("/discovery/findings")
        .and_then(Value::as_array)
        .filter(|items| (1..=512).contains(&items.len()))
        .context("Missing findings")?;
    let mut rows = Vec::with_capacity(findings.len());
    for finding in findings {
        let mut row = Map::new();
        for field in fields {
            let (target, selector) =
                field.split_once('=').context("Finding requires an alias")?;
            ensure!(
                !target.is_empty() &&
                    target.len() <= 128 &&
                    !row.contains_key(target),
                "Invalid finding target"
            );
            let value = match selector {
                "@observed_ms" => Value::String(
                    report
                        .get("observed_ms")
                        .and_then(Value::as_i64)
                        .context("Missing timestamp")?
                        .to_string(),
                ),
                "@step" => report.get("step").context("Missing step")?.clone(),
                _ => {
                    let key = selector
                        .strip_prefix("@finding.")
                        .context("Incompatible projection")?;
                    let field =
                        if let Some(metric) = key.strip_prefix("evidence.") {
                            finding
                                .get("evidence")
                                .and_then(|e| e.get(metric))
                                .filter(|n| n.is_number())
                        } else {
                            finding.get(key)
                        }
                        .context("Missing finding field")?;
                    field.clone()
                },
            };
            ensure!(
                (value.is_null() &&
                    matches!(
                        selector,
                        "@finding.p_value" |
                            "@finding.adjusted_p" |
                            "@finding.probability"
                    )) ||
                    value.is_number() ||
                    value.is_boolean() ||
                    value.as_str().is_some_and(|s| s.len() <= 1024),
                "Unsupported finding field"
            );
            row.insert(target.to_owned(), value);
        }
        rows.push(Value::Object(row));
    }
    Ok(rows)
}

/// Read scenario metadata only after the enclosing report is authenticated.
pub(super) fn scenario_record(report: &Value) -> Result<&Value> {
    let record = report.get("scenario").context("Missing scenario")?;
    check_scenario(record)?;
    Ok(record)
}

pub(super) fn check_scenario(record: &Value) -> Result<()> {
    ensure!(
        record.get("version").and_then(Value::as_u64) == Some(1) &&
            record.get("reference").and_then(Value::as_str).is_some_and(
                |s| s.len() == 64 &&
                    s.bytes()
                        .all(|b| b.is_ascii_hexdigit() &&
                            !b.is_ascii_uppercase())
            ),
        "Invalid scenario reference"
    );
    Ok(())
}

pub(super) fn result_rows(
    report: &Value,
    fields: &[String],
) -> Result<Vec<Value>> {
    if let Some(path) = fields.iter().find_map(|field| {
        field
            .split_once('=')
            .and_then(|(_, selector)| selector.strip_prefix("@table."))
    }) {
        ensure!(
            report.get("scenario").is_none() ||
                path.starts_with("scenario_") ||
                path.starts_with("decision_"),
            "Expected simulation table"
        );
        return tables::project(report, path, fields);
    }
    ensure!(
        report.get("scenario").is_none(),
        "Expected simulation table"
    );
    if fields.iter().any(|field| {
        field
            .split_once('=')
            .is_some_and(|(_, selector)| selector.starts_with("@finding."))
    }) {
        return finding_rows(report, fields);
    }
    let aggregate = report.get("aggregate").context("Missing aggregate")?;
    let mut constants = Map::new();
    let mut columns = std::collections::BTreeMap::new();
    let mut timeline = None;
    let mut tick = None;
    let mut names = std::collections::BTreeSet::new();
    for field in fields {
        let (target, selector) =
            field.split_once('=').unwrap_or((field, field));
        ensure!(
            !target.is_empty() && target.len() <= 128 && names.insert(target),
            "Duplicate or invalid target"
        );
        if selector == "@tick" {
            ensure!(tick.replace(target).is_none(), "Duplicate tick");
            continue;
        }
        let (key, path) = selector
            .split_once('.')
            .map_or((selector, None), |(key, name)| (key, Some(name)));
        let item = match selector {
            "@step" => report.get("step"),
            "@observed_ms" => report.get("observed_ms"),
            _ => aggregate.get(key),
        }
        .context("Missing prediction")?;
        if let Some(origin) = item.get("origin").and_then(Value::as_i64) {
            let step = item
                .get("step")
                .and_then(Value::as_i64)
                .filter(|n| *n > 0)
                .context("Invalid forecast stride")?;
            let points = trajectory(item, path)?;
            let grid = (origin, step, points.len());
            ensure!(
                timeline
                    .replace(grid)
                    .is_none_or(|previous| previous == grid),
                "Misaligned forecasts"
            );
            columns.insert(target, points);
        } else {
            let scalar = if let Some(name) = path {
                item.get("fields")
                    .and_then(|fields| fields.get(name))
                    .context("Missing structured value")?
            } else {
                item
            };
            ensure!(
                scalar.is_number() ||
                    scalar.is_boolean() ||
                    scalar.as_str().is_some_and(|s| s.len() <= 1024),
                "Unsupported scalar"
            );
            let value = if selector == "@observed_ms" {
                Value::String(
                    scalar.as_i64().context("Missing timestamp")?.to_string(),
                )
            } else {
                scalar.clone()
            };
            constants.insert(target.to_owned(), value);
        }
    }
    let Some((origin, step, horizon)) = timeline else {
        ensure!(tick.is_none(), "No forecast for tick");
        return Ok(vec![Value::Object(constants)]);
    };
    let tick = tick.context("A forecast must project @tick")?;
    let mut rows = Vec::with_capacity(horizon);
    let mut instant = origin;
    for offset in 0..horizon {
        instant = instant.checked_add(step).context("Forecast overflow")?;
        let mut row = constants.clone();
        row.insert(tick.to_owned(), Value::String(instant.to_string()));
        for (name, values) in &columns {
            row.insert(
                (*name).to_owned(),
                values
                    .get(offset)
                    .context("Missing forecast point")?
                    .clone(),
            );
        }
        rows.push(Value::Object(row));
    }
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::result_rows;

    #[test]
    fn optional_statistics_distinguish_explicit_null_from_missing()
    -> anyhow::Result<()> {
        let report = json!({"discovery":{"findings":[{"p_value":null},{"p_value":0.1}]}});
        assert_eq!(
            result_rows(&report, &["p=@finding.p_value".to_owned()])?,
            vec![json!({"p":null}), json!({"p":0.1})]
        );
        assert!(
            result_rows(&report, &["p=@finding.probability".to_owned()])
                .is_err()
        );
        let report = json!({"discovery":{"findings":[{"active":null}]}});
        assert!(
            result_rows(&report, &["a=@finding.active".to_owned()]).is_err()
        );
        Ok(())
    }

    #[test]
    fn finding_rows_bind_each_metric_to_its_own_comparison()
    -> anyhow::Result<()> {
        let report = json!({"observed_ms":23,"discovery":{"findings":[
            {"key":"a","value":-3.5,"active":true,"evidence":{"size":9}},
            {"key":"b","value":0.1,"active":false,"evidence":{"size":8}}
        ]}});
        let fields = [
            "score=@finding.value",
            "n=@finding.evidence.size",
            "group=@finding.key",
            "tick=@observed_ms",
        ]
        .map(str::to_owned);
        assert_eq!(
            result_rows(&report, &fields)?,
            vec![
                json!({"score":-3.5,"n":9,"group":"a","tick":"23"}),
                json!({"score":0.1,"n":8,"group":"b","tick":"23"})
            ]
        );
        for invalid in [
            vec!["x=@finding.probability"],
            vec!["x=@finding.value", "x=@finding.key"],
            vec!["x=@finding.value", "y=curve"],
            vec!["x=@finding.evidence"],
        ] {
            let fields =
                invalid.into_iter().map(str::to_owned).collect::<Vec<_>>();
            assert!(result_rows(&report, &fields).is_err());
        }
        Ok(())
    }

    #[test]
    fn aligns_future_ticks_and_never_implicitly_joins_forecasts()
    -> anyhow::Result<()> {
        let report = json!({"step":"pred","aggregate":{
            "curve":{"origin":8,"step":3,"point":[4.0,5.0],"quantiles":[{"probability":0.1,"values":[1.0,2.0]}]},
            "extra":{"fields":{"label":"A"}}}});
        let fields = [
            "tick=@tick",
            "x=curve",
            "y=curve.q0.1",
            "series=extra.label",
        ]
        .map(str::to_owned);
        assert_eq!(
            result_rows(&report, &fields)?,
            vec![
                json!({"tick":"11","x":4.0,"y":1.0,"series":"A"}),
                json!({"tick":"14","x":5.0,"y":2.0,"series":"A"})
            ]
        );
        assert!(result_rows(&report, &["z=curve.q0.9".to_owned()]).is_err());
        assert!(
            result_rows(
                &report,
                &["z=curve".to_owned(), "z=@step".to_owned()]
            )
            .is_err()
        );
        Ok(())
    }
}

#[cfg(test)]
mod table_tests {
    use serde_json::json;

    use super::result_rows;

    #[test]
    fn decision_metrics_require_the_bound_parent_and_search_proof()
    -> anyhow::Result<()> {
        let run = "a".repeat(64);
        let request = "4f9a2c01-c30b-4be2-a9ef-89c27eae368c";
        let proof = "b".repeat(64);
        let fields = ["error=@table.decision_metrics.mae".to_owned()];
        let tables = json!({"decision_metrics":[{"mae":2.5}]});
        let mut report = json!({
            "parent_run":run, "request_id":request,"observed_ms":800,
            "scenario":{"version":1,"reference":"c".repeat(64),"optimization":{"proof":proof}},
            "decision":{"version":1,"proof":proof,"origin":run,"sequence":6,
                "history":[
                    {"kind":"register","run":run},
                    {"kind":"approve"},{"kind":"execute"},{"kind":"observe"},{"kind":"freeze"},
                    {"kind":"observe","run":"d".repeat(64),"at_ms":800,"request_id":request}
                ],"tables":tables}
        });
        assert!(result_rows(&report, &fields).is_err());
        let properties = report
            .as_object_mut()
            .ok_or_else(|| anyhow::anyhow!("expected report"))?;
        properties.insert("parent_run".into(), json!("d".repeat(64)));
        assert_eq!(result_rows(&report, &fields)?, vec![json!({"error":2.5})]);
        assert!(result_rows(&json!({"tables":tables}), &fields).is_err());
        assert!(
            result_rows(
                &report,
                &[
                    "x=@table.decision_metrics.mae".into(),
                    "y=@table.scenario_solutions.cost".into()
                ]
            )
            .is_err()
        );
        for (path, value) in [
            ("/decision/proof", json!("f".repeat(64))),
            ("/decision/sequence", json!(5)),
            ("/decision/origin", json!("c".repeat(64))),
            ("/request_id", json!("other")),
            ("/observed_ms", json!(1)),
            ("/scenario", json!(null)),
        ] {
            let mut invalid = report.clone();
            *invalid
                .pointer_mut(path)
                .ok_or_else(|| anyhow::anyhow!("missing field"))? = value;
            assert!(result_rows(&invalid, &fields).is_err());
        }
        Ok(())
    }

    #[test]
    fn scenario_tables_require_versioned_provenance_and_a_single_grain()
    -> anyhow::Result<()> {
        let fields = ["amount=@table.scenario_outcomes.mean".to_owned()];
        let simulated = json!({"scenario":{"version":1,"reference":"b".repeat(64)},"aggregate":{"amount":10.0}});
        assert!(result_rows(&simulated, &["amount".into()]).is_err());
        let tables = json!({"scenario_outcomes":[{"mean":4.25}]});
        let report = json!({"scenario":{"version":1,"reference":"b".repeat(64),"tables":tables}});
        assert_eq!(
            result_rows(&report, &fields)?,
            vec![json!({"amount":4.25})]
        );
        for bad in [
            json!({"tables":tables}),
            json!({"scenario":{"version":2,"reference":"b".repeat(64),"tables":tables}}),
            json!({"scenario":{"version":1,"tables":tables}}),
        ] {
            assert!(result_rows(&bad, &fields).is_err());
        }
        assert!(
            result_rows(
                &report,
                &[
                    "amount=@table.scenario_outcomes.mean".into(),
                    "mixed=@table.steps.mean".into()
                ]
            )
            .is_err()
        );
        Ok(())
    }
    #[test]
    fn tables_preserve_row_identity_and_reject_implicit_joins()
    -> anyhow::Result<()> {
        let report = json!({"observed_ms":12,"step":"scan","tables":{"edges":[{"from":"a","weight":0.75,"n":3,"open":true},{"from":"b","weight":0.1,"n":2,"open":false}],"other":[{"n":1}]}});
        let fields = [
            "at=@observed_ms",
            "step=@step",
            "src=@table.edges.from",
            "w=@table.edges.weight",
            "n=@table.edges.n",
            "open=@table.edges.open",
        ]
        .map(str::to_owned);
        assert_eq!(
            result_rows(&report, &fields)?,
            vec![
                json!({"at":"12","step":"scan","src":"a","w":0.75,"n":3,"open":true}),
                json!({"at":"12","step":"scan","src":"b","w":0.1,"n":2,"open":false})
            ]
        );
        for invalid in [
            "x=@table.other.n",
            "x=@finding.key",
            "x=@table.edges.missing",
            "x=@table.edges.from.key",
            "x=foo",
            "src=@table.edges.n",
            "x=@table..n",
            "x=@table.edges",
            "@step",
        ] {
            assert!(
                result_rows(
                    &report,
                    &["src=@table.edges.from".to_owned(), invalid.to_owned()]
                )
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn table_scope_is_exact_and_never_falls_back_to_the_root()
    -> anyhow::Result<()> {
        let key = "a".repeat(32);
        let child = json!({"key":key,"parent":"b".repeat(32),"tables":{"steps":[{"n":1}]}});
        let report = json!({"tables":{"steps":[{"n":3}]},"nodes":[child]});
        let field = format!("amount=@table.{key}.steps.n");
        assert_eq!(
            result_rows(&report, std::slice::from_ref(&field))?,
            vec![json!({"amount":1})]
        );
        assert!(
            result_rows(
                &report,
                &[field.clone(), "total=@table.steps.n".to_owned()]
            )
            .is_err()
        );
        assert!(
            result_rows(
                &report,
                &[format!("amount=@table.{}.steps.n", "c".repeat(32))]
            )
            .is_err()
        );
        let report = json!({"nodes":[child,child]});
        assert!(result_rows(&report, &[field]).is_err());
        Ok(())
    }

    #[test]
    fn invalid_table_never_returns_a_partial_projection() {
        for rows in [
            json!([]),
            json!(vec![json!({"n":1}); 513]),
            json!([{"n":1},{"n":"1"}]),
            json!([{"n":1},{"n":1.5}]),
            json!([{"n":1},{"n":null}]),
            json!([{"n":1},{"n":2,"extra":42}]),
            json!([{"n":1,"extra":[0]}]),
            json!([{"n":1,"extra":"x".repeat(257)}]),
            json!([{"n":1},{"n":u64::MAX}]),
            json!([{"n":9007199254740992_i64}]),
            json!([{"n":-9007199254740992.0}]),
            json!([{"n":0,"constructor":true}]),
        ] {
            assert!(
                result_rows(
                    &json!({"tables":{"m":rows}}),
                    &["size=@table.m.n".into()]
                )
                .is_err()
            );
        }
    }
}
