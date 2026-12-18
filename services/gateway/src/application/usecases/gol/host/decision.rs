//! Typed decision controls on the existing, isolated replay boundary.
//! The scientific worker owns the method-specific assumptions and estimates.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use super::scope::hexadecimal;

/// A registration starts from an optimization. Subsequent commands must
/// preserve its decision lineage, and ordinary replays cannot discard it.
pub(super) fn check_predecessor(
    decision: &Value,
    report: &Value,
) -> Result<()> {
    if !decision.is_null() {
        let register =
            decision.get("kind").and_then(Value::as_str) == Some("register");
        ensure!(
            report
                .pointer("/scenario/optimization")
                .is_some_and(Value::is_object) &&
                register != report.get("decision").is_some(),
            "Wrong decision predecessor"
        );
    } else {
        ensure!(
            report.get("decision").is_none(),
            "Expected decision command"
        );
    }
    Ok(())
}

fn name(value: &str) -> bool {
    (1..=63).contains(&value.len()) &&
        value
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphabetic) &&
        value
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

fn scalar(value: f64) -> bool {
    value.abs() <= 9_007_199_254_740_991.0
}

fn label(value: &str, limit: usize) -> bool {
    !value.trim().is_empty() &&
        value.chars().count() <= limit &&
        !value.chars().any(char::is_control)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Protocol {
    indicator: String,
    population: String,
    nodes: Vec<String>,
    objective: String,
    threshold: f64,
    horizon_ms: u64,
    grace_ms: u64,
    design: String,
    assumptions: Vec<String>,
    cost_weight: f64,
    method: String,
    method_version: String,
}

impl Protocol {
    fn validate(&self) -> Result<()> {
        ensure!(
            name(&self.indicator) &&
                name(&self.population) &&
                name(&self.method) &&
                label(&self.method_version, 64) &&
                (1..=8).contains(&self.nodes.len()) &&
                self.nodes.iter().all(|n| hexadecimal(n, 32)) &&
                self.nodes.iter().collect::<BTreeSet<_>>().len() ==
                    self.nodes.len(),
            "Invalid study coordinates"
        );
        ensure!(
            matches!(self.objective.as_str(), "min" | "max") &&
                scalar(self.threshold) &&
                scalar(self.cost_weight) &&
                self.cost_weight >= 0.0 &&
                (1..=31_536_000_000).contains(&self.horizon_ms) &&
                self.grace_ms <= 31_536_000_000 &&
                matches!(
                    self.design.as_str(),
                    "randomized" | "observational"
                ) &&
                self.assumptions.len() <= 32 &&
                self.assumptions.iter().collect::<BTreeSet<_>>().len() ==
                    self.assumptions.len() &&
                self.assumptions.iter().all(|a| name(a)),
            "Invalid study boundaries"
        );
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Observation {
    unit: String,
    node: String,
    context: String,
    arm: String,
    at_ms: u64,
    value: Value,
    propensity: Value,
}

pub(super) fn check_rows(rows: &Value) -> Result<()> {
    let rows = rows
        .as_array()
        .filter(|v| (1..=64).contains(&v.len()))
        .context("Invalid outcome batch")?;
    let mut seen = BTreeSet::new();
    for row in rows {
        let row = Observation::deserialize(row)?;
        ensure!(
            (1..=64).contains(&row.unit.len()) &&
                row.unit
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() ||
                        matches!(c, b'_' | b'-')) &&
                seen.insert(row.unit) &&
                hexadecimal(&row.node, 32) &&
                name(&row.context) &&
                matches!(row.arm.as_str(), "reference" | "chosen") &&
                (1..=9_007_199_254_740_991).contains(&row.at_ms) &&
                (row.value.is_null() ||
                    row.value.as_f64().is_some_and(scalar)) &&
                (row.propensity.is_null() ||
                    row.propensity
                        .as_f64()
                        .is_some_and(|p| (0.0..=1.0).contains(&p))),
            "Invalid outcome"
        );
    }
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Study {
    entity: String,
    run: String,
    graph: String,
}

impl Study {
    fn validate(&self) -> Result<()> {
        ensure!(
            (1..=128).contains(&self.entity.len()) &&
                self.entity
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() ||
                        matches!(c, b'_' | b'-')) &&
                hexadecimal(&self.run, 64) &&
                name(&self.graph),
            "Invalid study identity"
        );
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Control {
    Register {
        version: u8,
        protocol: Protocol,
        study: Option<Study>,
    },
    Approve {
        version: u8,
        candidate: String,
        reason: String,
    },
    Execute {
        version: u8,
        fraction: f64,
        receipt: String,
    },
    Observe {
        version: u8,
        #[serde(default)]
        rows: Value,
        #[serde(default)]
        key: Value,
        #[serde(default)]
        sha256: Value,
    },
    Freeze {
        version: u8,
    },
}

pub(super) fn validate(control: &Value) -> Result<()> {
    match Control::deserialize(control)? {
        Control::Register {
            version: 1,
            protocol,
            study,
        } => {
            protocol.validate()?;
            if let Some(link) = study {
                link.validate()?;
            } else {
                ensure!(
                    control.get("study").is_none(),
                    "Expected study coordinate"
                );
            }
        },
        Control::Approve {
            version: 1,
            candidate,
            reason,
        } => ensure!(
            name(&candidate) && label(&reason, 256),
            "Invalid approval"
        ),
        Control::Execute {
            version: 1,
            fraction,
            receipt,
        } => ensure!(
            fraction > 0.0 && fraction <= 1.0 && label(&receipt, 128),
            "Invalid execution"
        ),
        Control::Observe {
            version: 1,
            rows,
            key,
            sha256,
        } => {
            if control.get("rows").is_some() {
                ensure!(
                    control.get("key").is_none() &&
                        control.get("sha256").is_none(),
                    "Ambiguous observation source"
                );
                check_rows(&rows)?;
            } else {
                ensure!(
                    key.as_str().is_some_and(|v| label(v, 1024)) &&
                        sha256.as_str().is_some_and(|v| hexadecimal(v, 64)),
                    "Unpinned observation source"
                );
            }
        },
        Control::Freeze { version: 1 } => {},
        _ => anyhow::bail!("Unsupported decision version"),
    }
    Ok(())
}

fn digest<'a>(object: &'a Value, field: &str) -> Result<&'a str> {
    object
        .get(field)
        .and_then(Value::as_str)
        .filter(|s| hexadecimal(s, 64))
        .context("Invalid decision coordinate")
}

/// Check the authenticated report's links before any direct or table release.
pub(super) fn record(report: &Value) -> Result<&Value> {
    let decision = report.get("decision").context("Missing decision")?;
    let search = super::result_rows::scenario_record(report)?
        .get("optimization")
        .context("Missing optimization")?;
    let history = decision
        .get("history")
        .and_then(Value::as_array)
        .filter(|h| (1..=32).contains(&h.len()))
        .context("Missing decision history")?;
    let first = history.first().context("Missing registration")?;
    let last = history.last().context("Missing event")?;
    let request = report
        .get("request_id")
        .and_then(Value::as_str)
        .context("Missing request")?;
    let stamp = report
        .get("observed_ms")
        .and_then(Value::as_i64)
        .context("Missing occurrence")?;
    ensure!(
        decision.get("version").and_then(Value::as_u64) == Some(1) &&
            decision.get("sequence").and_then(Value::as_u64) ==
                Some(u64::try_from(history.len())?) &&
            digest(decision, "proof")? == digest(search, "proof")? &&
            digest(decision, "origin")? == digest(first, "run")? &&
            first.get("kind").and_then(Value::as_str) == Some("register"),
        "Unbound decision evidence"
    );
    ensure!(
        digest(report, "parent_run")? == digest(last, "run")? &&
            uuid::Uuid::parse_str(request).is_ok_and(|id| !id.is_nil()) &&
            last.get("request_id").and_then(Value::as_str) == Some(request) &&
            last.get("at_ms").and_then(Value::as_i64) == Some(stamp),
        "Unbound decision transition"
    );
    Ok(decision)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::{check_predecessor, check_rows, validate};

    #[test]
    fn registration_opens_a_lineage_that_cannot_be_reset_or_dropped()
    -> anyhow::Result<()> {
        let start = json!({"kind":"register"});
        let next = json!({"kind":"approve"});
        let empty = json!(null);
        let optimized = json!({"scenario":{"optimization":{}}});
        let registered = json!({"scenario":{"optimization":{}},"decision":{}});
        check_predecessor(&empty, &optimized)?;
        check_predecessor(&start, &optimized)?;
        check_predecessor(&next, &registered)?;
        assert!(check_predecessor(&start, &registered).is_err());
        assert!(check_predecessor(&next, &optimized).is_err());
        assert!(check_predecessor(&empty, &registered).is_err());
        assert!(check_predecessor(&start, &json!({"scenario":{}})).is_err());
        Ok(())
    }

    #[test]
    fn bounded_outcomes_preserve_missing_values_and_unit_identity()
    -> anyhow::Result<()> {
        let row = |value| json!({"unit":"u_1","context":"cold","node":"b".repeat(32),"arm":"chosen","at_ms":2000,"value":value,"propensity":null});
        let missing = row(json!(null));
        check_rows(&json!([missing]))?;
        assert!(check_rows(&json!([missing, missing])).is_err());
        assert!(
            check_rows(&json!([row(json!(9_007_199_254_740_992_u64))]))
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn proposed_method_is_open_but_the_protocol_shape_is_fixed()
    -> anyhow::Result<()> {
        let register = |assumptions| {
            json!({
                "kind":"register","version":1,"protocol":{
                    "indicator":"m","population":"group","nodes":["a".repeat(32)],
                    "objective":"min","threshold":2,"horizon_ms":20000,"grace_ms":20,
                    "design":"observational","assumptions":assumptions,"cost_weight":1,
                    "method":"extension","method_version":"next"
                }
            })
        };
        let mut linked = register(json!(["support"]));
        validate(&linked)?;
        let study =
            json!({"entity":"line_01","run":"a".repeat(64),"graph":"queue"});
        let object = linked
            .as_object_mut()
            .ok_or_else(|| anyhow::anyhow!("object"))?;
        object.insert("study".to_owned(), study);
        validate(&linked)?;
        let claim = linked
            .get_mut("study")
            .and_then(serde_json::Value::as_object_mut)
            .ok_or_else(|| anyhow::anyhow!("study"))?;
        claim.insert("digest".to_owned(), json!("f".repeat(64)));
        assert!(validate(&linked).is_err());
        assert!(validate(&register(json!(["support", "support"]))).is_err());
        Ok(())
    }
}
