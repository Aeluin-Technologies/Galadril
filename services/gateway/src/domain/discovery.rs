//! Reconstruct an authorized, bounded timeline from immutable observations.
//! Missing findings convey no evidence. Only explicit outcomes change state.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::{Value, json};

pub(crate) const HISTORY_LIMIT: u8 = 32;

/// The producer fingerprint is used for isolation only and never serialized.
pub(crate) struct ReleasedReport {
    pub(crate) producer: [u8; 32],
    pub(crate) event: String,
    pub(crate) encoded: String,
}

#[derive(Deserialize)]
struct Report {
    revision: String,
    parent_run: Option<String>,
    scenario: Option<serde::de::IgnoredAny>,
    run_id: String,
    observed_ms: i64,
    nodes: Vec<Node>,
    discovery: Discovery,
}

#[derive(Deserialize)]
struct Node {
    key: String,
}

#[derive(Deserialize)]
struct Discovery {
    series: String,
    method: String,
    evaluation: String,
    assumptions: String,
    alpha: f64,
    family_size: usize,
    axes: Vec<Value>,
    #[serde(rename = "truncated")]
    _truncated: bool,
    findings: Vec<Finding>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Kind {
    Observation,
    Score,
    Test,
    Prediction,
    Hypothesis,
}

#[derive(Deserialize)]
struct Finding {
    key: String,
    node: String,
    phenomenon: String,
    kind: Kind,
    active: bool,
    value: f64,
    threshold: f64,
    evidence: BTreeMap<String, f64>,
    p_value: Option<f64>,
    adjusted_p: Option<f64>,
    probability: Option<f64>,
}

fn hex(value: &str, size: usize) -> bool {
    value.len() == size &&
        value.bytes().all(|byte| {
            byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase()
        })
}

fn name(value: &str) -> bool {
    (1..=128).contains(&value.len()) &&
        value.starts_with(|ch: char| ch.is_ascii_alphabetic() || ch == '_') &&
        value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

impl Finding {
    fn valid(&self, discovery: &Discovery) -> bool {
        if let (Some(raw), Some(adjusted)) = (self.p_value, self.adjusted_p) {
            let Ok(size) = u32::try_from(discovery.family_size) else {
                return false;
            };
            let expected = (raw * f64::from(size)).min(1.0);
            if (self.active && adjusted > discovery.alpha) ||
                (adjusted - expected).abs() > 8.0 * f64::EPSILON * expected
            {
                return false;
            }
        }
        let test = matches!(self.kind, Kind::Test);
        hex(&self.key, 32) &&
            (test == self.p_value.is_some()) &&
            (test == self.adjusted_p.is_some()) &&
            (matches!(self.kind, Kind::Prediction) ==
                self.probability.is_some()) &&
            (1..=128).contains(&self.phenomenon.chars().count()) &&
            self.value.is_finite() &&
            self.threshold.is_finite() &&
            (1..=16).contains(&self.evidence.len()) &&
            self.evidence
                .iter()
                .all(|(key, value)| name(key) && value.is_finite()) &&
            [self.p_value, self.adjusted_p, self.probability]
                .into_iter()
                .flatten()
                .all(|score| (0.0..=1.0).contains(&score))
    }
}

impl Discovery {
    fn valid(&self) -> bool {
        name(&self.series) &&
            (1..=128).contains(&self.method.chars().count()) &&
            (1..=128).contains(&self.evaluation.chars().count()) &&
            (1..=256).contains(&self.assumptions.chars().count()) &&
            self.alpha > 0.0 &&
            self.alpha < 1.0 &&
            self.family_size <= 4096 &&
            self.findings.len() <= self.family_size &&
            (1..=12).contains(&self.axes.len())
    }
}

impl Report {
    fn parse(encoded: &str) -> Option<Self> {
        let report: Self = serde_json::from_str(encoded).ok()?;
        let nodes: BTreeSet<_> =
            report.nodes.iter().map(|node| node.key.as_str()).collect();
        let mut keys = BTreeSet::new();
        if report.parent_run.is_some() ||
            report.scenario.is_some() ||
            !hex(&report.run_id, 64) ||
            report.observed_ms.unsigned_abs() > 9_007_199_254_740_991 ||
            !report.discovery.valid() ||
            !(1..=512).contains(&nodes.len()) ||
            nodes.len() != report.nodes.len() ||
            nodes.iter().any(|key| !hex(key, 32)) ||
            report.discovery.findings.len() > 512 ||
            report.discovery.findings.iter().any(|item| {
                !item.valid(&report.discovery) ||
                    !nodes.contains(item.node.as_str()) ||
                    !keys.insert(&item.key)
            })
        {
            return None;
        }
        Some(report)
    }
}

#[derive(Default)]
struct Track {
    first: Option<String>,
    previous: Option<String>,
    observations: usize,
    active: bool,
    opened: bool,
}

impl Track {
    fn record(
        &mut self,
        active: bool,
        run: &str,
        observation: &mut Value,
    ) -> Result<()> {
        let status = match (self.active, active, self.opened) {
            (false, true, false) => "opened",
            (false, true, true) => "reopened",
            (true, true, _) => "reevaluated",
            (true, false, _) => "resolved",
            (false, false, _) => "inactive",
        };
        self.active = active;
        self.opened |= active;
        self.observations += 1;
        self.first.get_or_insert_with(|| run.to_owned());
        let fields =
            observation.as_object_mut().context("Malformed finding")?;
        fields.insert("first_run".into(), json!(self.first));
        fields.insert(
            "previous_run".into(),
            json!(self.previous.replace(run.to_owned())),
        );
        fields.insert("observations".into(), json!(self.observations));
        fields.insert("status".into(), json!(status));
        Ok(())
    }
}

/// Preserve report evidence and identifiers while annotating each finding
/// from the visible prefix alone.
///
/// # Errors
/// Rejects an inconsistent envelope or a response beyond the transport budget.
pub(crate) fn history(released: Vec<ReleasedReport>) -> Result<Vec<String>> {
    ensure!(
        released.len() <= usize::from(HISTORY_LIMIT),
        "History too large"
    );
    let mut reports: Vec<_> = released
        .into_iter()
        .filter_map(|row| {
            Report::parse(&row.encoded).map(|report| (report, row))
        })
        .collect();
    reports.sort_by(|(a, left), (b, right)| {
        (a.observed_ms, &a.run_id, &left.event).cmp(&(
            b.observed_ms,
            &b.run_id,
            &right.event,
        ))
    });
    let mut seen = BTreeSet::new();
    let mut tracks: BTreeMap<_, Track> = BTreeMap::new();
    let mut result = Vec::new();
    for (report, row) in reports {
        if !seen.insert((row.producer, report.run_id.clone())) {
            continue;
        }
        let mut body: Value = serde_json::from_str(&row.encoded)?;
        let object = body.as_object_mut().context("Malformed report")?;
        object.insert("event_id".into(), json!(row.event));
        object.insert("history_limit".into(), json!(HISTORY_LIMIT));
        let findings = body
            .pointer_mut("/discovery/findings")
            .and_then(Value::as_array_mut)
            .context("Malformed findings")?;
        ensure!(
            findings.len() == report.discovery.findings.len(),
            "Mismatched observations"
        );
        for (observation, item) in
            findings.iter_mut().zip(report.discovery.findings)
        {
            let group = (
                row.producer,
                report.revision.clone(),
                report.discovery.series.clone(),
                item.key,
            );
            tracks.entry(group).or_default().record(
                item.active,
                &report.run_id,
                observation,
            )?;
        }
        let encoded = serde_json::to_string(&body)?;
        ensure!(encoded.len() <= 262_144, "Discovery response too large");
        result.push(encoded);
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use anyhow::{Context, Result};
    use serde_json::{Value, json};

    use super::{ReleasedReport, history};

    fn observed(ms: u8, producer: u8, active: Option<bool>) -> ReleasedReport {
        let findings: Vec<_> = active.into_iter().map(|active| {
            json!({
                "key":"a".repeat(32), "node":"b".repeat(32),
                "phenomenon":"change", "kind":"test", "active":active,
                "value":1.5, "threshold":0.5, "evidence":{"sample_count":9.0},
                "p_value":0.04, "adjusted_p":0.04
            })
        }).collect();
        let body = json!({
            "revision":"r", "run_id":format!("{ms:064x}"), "observed_ms":ms,
            "nodes":[{"key":"b".repeat(32)}],
            "discovery":{
                "series":"daily", "method":"test", "evaluation":"in-sample",
                "assumptions":"independent", "alpha":0.05, "family_size":1,
                "axes":[{"kind":"category","field":"x"}],
                "findings":findings, "truncated":false
            }
        });
        ReleasedReport {
            producer: [producer; 32],
            event: format!("event-{ms}"),
            encoded: body.to_string(),
        }
    }

    #[test]
    fn inconsistent_significance_cannot_change_tracking() -> Result<()> {
        for (old, new) in [
            (r#""family_size":1"#, r#""family_size":2"#),
            (r#""alpha":0.05"#, r#""alpha":0.02"#),
        ] {
            let mut item = observed(1, 1, Some(true));
            item.encoded = item.encoded.replace(old, new);
            assert!(history(vec![item])?.is_empty());
        }
        Ok(())
    }

    #[test]
    fn simulation_is_not_an_observed_incident() -> Result<()> {
        let mut item = observed(1, 1, Some(true));
        item.encoded =
            item.encoded
                .replacen('{', r#"{"scenario":{"version":1},"#, 1);
        assert!(history(vec![item])?.is_empty());
        Ok(())
    }

    #[test]
    fn replay_does_not_reopen_an_older_incident() -> Result<()> {
        let mut replay = observed(3, 1, Some(true));
        replay.encoded = replay.encoded.replacen(
            '{',
            &format!("{{\"parent_run\":\"{}\",", "a".repeat(64)),
            1,
        );
        let rows = history(vec![
            observed(1, 1, Some(true)),
            observed(2, 1, Some(false)),
            replay,
        ])?;
        assert_eq!(rows.len(), 2);
        assert!(rows.last().is_some_and(|s| s.contains("resolved")));
        Ok(())
    }

    #[test]
    fn different_series_and_revisions_never_share_transitions() -> Result<()> {
        for (from, to) in [
            ("daily", "weekly"),
            (r#""revision":"r""#, r#""revision":"other""#),
        ] {
            let mut other = observed(2, 1, Some(false));
            other.encoded = other.encoded.replace(from, to);
            let rows = history(vec![observed(1, 1, Some(true)), other])?;
            let negative: Value = serde_json::from_str(
                rows.last().context("Missing negative")?,
            )?;
            assert_eq!(
                negative.pointer("/discovery/findings/0/status"),
                Some(&json!("inactive"))
            );
            assert_eq!(
                negative.pointer("/discovery/findings/0/previous_run"),
                Some(&Value::Null)
            );
        }
        Ok(())
    }

    #[test]
    fn only_explicit_findings_transition_in_observation_order() -> Result<()> {
        let results = history(vec![
            observed(6, 1, Some(true)),
            observed(3, 1, None),
            observed(2, 1, Some(true)),
            observed(2, 1, Some(true)),
            observed(5, 1, Some(false)),
            observed(4, 1, Some(true)),
            observed(1, 1, Some(false)),
            observed(7, 2, Some(false)),
        ])?;
        let rows: Vec<Value> = results
            .iter()
            .map(|text| serde_json::from_str(text))
            .collect::<serde_json::Result<_>>()?;
        let statuses: Vec<_> = rows
            .iter()
            .filter_map(|row| {
                row.pointer("/discovery/findings/0/status")
                    .and_then(Value::as_str)
            })
            .collect();
        assert_eq!(
            statuses,
            [
                "inactive",
                "opened",
                "reevaluated",
                "resolved",
                "reopened",
                "inactive"
            ]
        );
        assert_eq!(rows.len(), 7);
        let reopened = rows
            .iter()
            .find(|row| row.get("observed_ms") == Some(&json!(6)));
        assert_eq!(
            reopened.and_then(
                |row| row.pointer("/discovery/findings/0/previous_run")
            ),
            Some(&json!(format!("{:064x}", 5)))
        );
        assert_eq!(
            reopened.and_then(
                |row| row.pointer("/discovery/findings/0/observations")
            ),
            Some(&json!(5))
        );
        assert!(rows.iter().all(|row| row.get("producer").is_none() &&
            row.get("history_limit") == Some(&json!(32))));
        Ok(())
    }

    #[test]
    fn invalid_or_missing_evidence_cannot_resolve_a_discovery() -> Result<()> {
        let mut malformed = observed(2, 1, Some(false));
        malformed.encoded =
            malformed.encoded.replace(&"b".repeat(32), "invalid");
        let reports = history(vec![
            observed(1, 1, Some(true)),
            malformed,
            observed(3, 1, Some(true)),
        ])?;
        assert_eq!(reports.len(), 2);
        assert!(
            reports
                .last()
                .is_some_and(|text| text.contains("reevaluated"))
        );
        Ok(())
    }
}
