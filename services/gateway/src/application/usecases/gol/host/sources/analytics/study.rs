//! Project selected record columns only after release of the signed study.
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::column;

#[derive(Deserialize)]
struct Study {
    version: u32,
    records: Vec<Record>,
}

#[derive(Deserialize, Serialize)]
struct Record {
    graph: String,
    kind: String,
    source: String,
    target: String,
    method: String,
    status: String,
    detail: String,
    scale: u32,
    lag: u32,
    samples: u32,
    value: Option<f64>,
    lower: Option<f64>,
    upper: Option<f64>,
    probability: Option<f64>,
}

impl Record {
    fn project(&self, run: &str, fields: &[String]) -> Result<Value> {
        ensure!(
            self.scale > 0 &&
                self.lower.zip(self.upper).is_none_or(|(lo, hi)| lo <= hi) &&
                self.probability.is_none_or(|p| (0.0..=1.0).contains(&p)),
            "Invalid study measurements"
        );
        let record = serde_json::to_value(self)?;
        let mut row = serde_json::Map::new();
        for field in fields {
            let (alias, selector) = column(field);
            let value = match selector {
                "@id" => continue,
                "@study.run" => json!(run),
                other => other
                    .strip_prefix("@study.")
                    .and_then(|name| record.get(name))
                    .context("Invalid study field")?
                    .clone(),
            };
            row.insert(alias.into(), value);
        }
        Ok(Value::Object(row))
    }
}

/// Resolve only a declared, active hypothesis. Estimates, invalidations
/// and discovery candidates do not supply a causal model for registration.
pub(in crate::application::usecases::gol::host::sources) fn hypothesis(
    value: &Value,
    graph: &str,
) -> Result<()> {
    let study = read(value)?;
    let mut found = false;
    for record in study.records {
        if record.graph == graph && record.kind == "hypothesis" {
            ensure!(record.status == "assumed", "Inactive hypothesis");
            found = true;
        }
    }
    ensure!(found, "Missing hypothesis");
    Ok(())
}

pub(super) fn rows(
    value: &Value,
    run: &str,
    fields: &[String],
) -> Result<Vec<Value>> {
    read(value)?
        .records
        .iter()
        .map(|record| record.project(run, fields))
        .collect()
}

fn read(value: &Value) -> Result<Study> {
    let study = value
        .get("investigation")
        .and_then(Value::as_str)
        .filter(|s| s.len() <= 1_048_576)
        .context("Study unavailable")?;
    let study: Study = serde_json::from_str(study)
        .map_err(|_| anyhow::anyhow!("Malformed investigation"))?;
    ensure!(
        study.version == 1 && (1..=512).contains(&study.records.len()),
        "Unsupported study"
    );
    Ok(study)
}
