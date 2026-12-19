//! Materialize a signed result as typed GOL row proposals. The receiving
//! block still validates every row against its authorized input projection.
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

pub(super) fn result_rows(
    report: &Value,
    fields: &[String],
) -> Result<Vec<Value>> {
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
