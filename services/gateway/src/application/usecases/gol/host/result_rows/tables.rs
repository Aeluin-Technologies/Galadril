//! Project one named grain from a signed report without implicit joins.
use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde_json::{Map, Value};

fn identifier(name: &str) -> bool {
    !matches!(name, "__proto__" | "constructor" | "prototype") &&
        (1..=128).contains(&name.len()) &&
        name.bytes().enumerate().all(|(index, c)| {
            c.is_ascii_alphabetic() ||
                c == b'_' ||
                (index > 0 && c.is_ascii_digit())
        })
}

#[derive(PartialEq, Eq)]
enum Kind {
    Integer,
    Decimal,
    Text,
    Logical,
}

fn schema(row: &Value) -> Result<BTreeMap<&str, Kind>> {
    let values = row.as_object().context("Expected table row")?;
    ensure!((1..=32).contains(&values.len()), "Invalid table width");
    values
        .iter()
        .map(|(key, value)| {
            ensure!(identifier(key), "Invalid table column");
            let kind = match value {
                Value::Number(n)
                    if n.as_i64()
                        .is_some_and(|v| v.unsigned_abs() < (1_u64 << 53)) =>
                {
                    Kind::Integer
                },
                Value::Number(n)
                    if n.is_f64() &&
                        n.as_f64().is_some_and(|v| {
                            v.abs() <= 9_007_199_254_740_991.0
                        }) =>
                {
                    Kind::Decimal
                },
                Value::String(s) if (1..=256).contains(&s.chars().count()) => {
                    Kind::Text
                },
                Value::Bool(_) => Kind::Logical,
                _ => anyhow::bail!("Invalid table scalar"),
            };
            Ok((key.as_str(), kind))
        })
        .collect()
}

enum Column<'a> {
    Metadata(Value),
    Field(&'a str),
}

fn columns<'a>(
    report: &Value,
    table: &str,
    fields: &'a [String],
) -> Result<Vec<(&'a str, Column<'a>)>> {
    let mut aliases = BTreeSet::new();
    fields
        .iter()
        .map(|field| {
            let (target, selector) = field
                .split_once('=')
                .context("Table column requires an alias")?;
            ensure!(
                identifier(target) && aliases.insert(target),
                "Invalid table alias"
            );
            let column = match selector {
                "@observed_ms" => Column::Metadata(Value::String(
                    report
                        .get("observed_ms")
                        .and_then(Value::as_i64)
                        .context("Missing timestamp")?
                        .to_string(),
                )),
                "@step" => Column::Metadata(Value::String(
                    report
                        .get("step")
                        .and_then(Value::as_str)
                        .filter(|s| (1..=128).contains(&s.len()))
                        .context("Missing step")?
                        .to_owned(),
                )),
                _ => {
                    let (name, key) = selector
                        .strip_prefix("@table.")
                        .and_then(|s| s.rsplit_once('.'))
                        .context("Expected a table field")?;
                    ensure!(
                        name == table && identifier(key),
                        "Incompatible table column"
                    );
                    Column::Field(key)
                },
            };
            Ok((target, column))
        })
        .collect()
}

fn scope<'a>(
    report: &'a Value,
    grain: &'a str,
) -> Result<(&'a Value, &'a str)> {
    if grain.starts_with("decision_") {
        ensure!(
            report
                .get("tables")
                .and_then(|tables| tables.get(grain))
                .is_none() &&
                report
                    .pointer("/scenario/tables")
                    .and_then(|tables| tables.get(grain))
                    .is_none(),
            "Ambiguous decision table"
        );
        return Ok((super::super::decision::record(report)?, grain));
    }
    if grain.starts_with("scenario_") {
        ensure!(
            report
                .get("tables")
                .and_then(|tables| tables.get(grain))
                .is_none(),
            "Ambiguous scenario table"
        );
        return Ok((super::scenario_record(report)?, grain));
    }
    let Some((key, name)) = grain.split_once('.') else {
        return Ok((report, grain));
    };
    ensure!(
        !name.starts_with("decision_") &&
            !name.starts_with("scenario_") &&
            key.len() == 32 &&
            key.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
        "Invalid table node"
    );
    let nodes = report
        .get("nodes")
        .and_then(Value::as_array)
        .filter(|nodes| nodes.len() <= 512)
        .context("Missing nodes")?;
    let mut matched = nodes
        .iter()
        .filter(|node| node.get("key").and_then(Value::as_str) == Some(key));
    let selected = matched.next().context("Missing node")?;
    ensure!(
        matched.next().is_none() &&
            selected.get("parent").and_then(Value::as_str).is_some(),
        "Expected one child"
    );
    Ok((selected, name))
}

pub(super) fn project(
    report: &Value,
    path: &str,
    fields: &[String],
) -> Result<Vec<Value>> {
    let (grain, _) = path.rsplit_once('.').context("Missing table name")?;
    let (selected, table) = scope(report, grain)?;
    ensure!(
        identifier(table) && (1..=32).contains(&fields.len()),
        "Invalid table request"
    );
    let rows = selected
        .get("tables")
        .and_then(Value::as_object)
        .filter(|tables| (1..=16).contains(&tables.len()))
        .and_then(|tables| tables.get(table))
        .and_then(Value::as_array)
        .filter(|items| (1..=512).contains(&items.len()))
        .context("Missing table")?;
    let expected = schema(rows.first().context("Empty table")?)?;
    let projection = columns(report, grain, fields)?;
    let mut result = Vec::with_capacity(rows.len());
    for row in rows {
        ensure!(schema(row)? == expected, "Inconsistent table schema");
        let mut output = Map::new();
        for (alias, column) in &projection {
            let value = match column {
                Column::Field(key) => {
                    row.get(*key).context("Missing table column")?
                },
                Column::Metadata(v) => v,
            };
            output.insert((*alias).to_owned(), value.clone());
        }
        result.push(Value::Object(output));
    }
    Ok(result)
}
