//! Scenario graphs are sealed at publication. Replays can only replace arms
//! within the published variable domains. Scientific capabilities belong to
//! the executing method, not to the Registry.

mod optimization;

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use super::required_string;

fn only(value: &Value, keys: &[&str]) -> bool {
    value
        .as_object()
        .is_some_and(|map| map.keys().all(|k| keys.contains(&k.as_str())))
}

fn direct(step: &Value, source: &str) -> bool {
    step.get("ontology_required").and_then(Value::as_bool) == Some(true) &&
        matches!(step.get("input_from").and_then(Value::as_array).map(Vec::as_slice),Some([id]) if id.as_str()==Some(source))
}

/// The shared ingestion validator has already checked media, effect sets,
/// symbol agreement and the selected direct consumer. Accept only complete
/// ingestion declarations alongside the original text source fields.
/// An attachment has no trigger and cannot introduce another graph edge.
fn isolated_source(source: &Value, step: &Value) -> bool {
    const TEXT: &[&str] = &[
        "id",
        "parser",
        "source_kind",
        "topic",
        "match_pattern",
        "schema_path",
    ];
    const INGESTION: &[&str] = &[
        "group_id",
        "content_types",
        "ingestion_block",
        "ingestion",
        "secondary_ingestion",
    ];
    if source.get("parser").and_then(Value::as_str) != Some("text") {
        return false;
    }
    if only(source, TEXT) {
        return true;
    }
    source.get("ingestion").is_some_and(Value::is_object) &&
        source.get("ingestion_block") == step.get("step") &&
        source.as_object().is_some_and(|fields| {
            fields.keys().all(|key| {
                TEXT.contains(&key.as_str()) ||
                    INGESTION.contains(&key.as_str())
            })
        })
}

/// Restrict the entire pipeline to one isolated execution and one report.
///
/// # Errors
/// Rejects unbound data fields, effectful routes or an invalid plan.
pub(super) fn validate_graph(
    sources: &[Value],
    steps: &[Value],
    step: &Value,
    value: &Value,
) -> Result<()> {
    let [source] = sources else {
        anyhow::bail!("scenario_requires_one_input")
    };
    ensure!(
        isolated_source(source, step) &&
            steps.len() == 2 &&
            step.get("type").and_then(Value::as_str) == Some("inference") &&
            direct(step, required_string(source, "id", "scenario")?) &&
            only(
                step,
                &[
                    "step",
                    "type",
                    "input_from",
                    "model",
                    "ontology_required",
                    "params"
                ]
            ),
        "scenario_requires_isolated_inference"
    );
    let params = step.get("params").context("missing_scenario_parameters")?;
    ensure!(
        only(
            params,
            &[
                "gol_symbol_key",
                "gol_transfer_symbol_key",
                "partition",
                "scenario",
                "ontology_id"
            ]
        ),
        "invalid_scenario_parameters"
    );
    let symbol =
        required_string(params, "gol_transfer_symbol_key", "scenario")?;
    let sink = steps
        .iter()
        .find(|s| s.get("type").and_then(Value::as_str) == Some("sink"))
        .context("missing_scenario_sink")?;
    let event = sink.get("params").context("missing_scenario_event")?;
    let fields = [
        "gol_symbol_key",
        "gol_transfer_symbol_key",
        "gol_event_symbol_key",
    ];
    ensure!(
        direct(sink, required_string(step, "step", "scenario")?) &&
            only(
                sink,
                &[
                    "step",
                    "type",
                    "input_from",
                    "connector",
                    "ontology_required",
                    "params"
                ]
            ) &&
            sink.get("connector").and_then(Value::as_str) ==
                Some("postgres") &&
            only(
                event,
                &[
                    "gol_symbol_key",
                    "gol_transfer_symbol_key",
                    "gol_event_symbol_key",
                    "ontology_id"
                ]
            ) &&
            fields.iter().all(
                |k| event.get(*k).and_then(Value::as_str) == Some(symbol)
            ),
        "scenario_requires_terminal_report"
    );
    let features = params
        .pointer("/partition/features")
        .and_then(Value::as_array)
        .context("missing_scenario_features")?;
    let axes = params
        .pointer("/partition/axes")
        .and_then(Value::as_array)
        .context("missing_scenario_axes")?;
    let fields = features
        .iter()
        .chain(axes.iter().filter_map(|a| a.get("field")))
        .filter_map(Value::as_str)
        .collect::<BTreeSet<_>>();
    let plan = Plan::deserialize(value).context("invalid_scenario")?;
    plan.validate(&fields)?;
    plan.check_variants(&plan.variants)
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Plan {
    version: u8,
    #[serde(default)]
    seed: u32,
    #[serde(default = "one")]
    horizon: u8,
    #[serde(default = "one")]
    replications: u16,
    #[serde(default = "one")]
    workers: u8,
    #[serde(default = "budget")]
    budget: u32,
    variables: Vec<Variable>,
    stages: Vec<Stage>,
    observe: Vec<String>,
    target: Option<Condition>,
    variants: Vec<Variant>,
    #[serde(default = "root_level")]
    levels: Vec<u8>,
    #[serde(default)]
    links: Vec<Link>,
    optimization: Option<optimization::Problem>,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Link {
    source: String,
    target: String,
    variable: String,
    into: String,
    weight: f64,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Variable {
    name: String,
    #[serde(default)]
    mutable: bool,
    min: Option<f64>,
    max: Option<f64>,
    value: Option<f64>,
    field: Option<String>,
    metric: Option<String>,
    #[serde(default)]
    spread: f64,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Stage {
    id: String,
    method: String,
    version: String,
    inputs: BTreeMap<String, String>,
    outputs: BTreeMap<String, String>,
    #[serde(default)]
    options: BTreeMap<String, Value>,
}

#[derive(Clone, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Condition {
    variable: String,
    op: String,
    threshold: f64,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Variant {
    name: String,
    changes: Vec<Change>,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Change {
    variable: String,
    value: f64,
    at: Option<u8>,
    until: Option<u8>,
    when: Option<Condition>,
    node: Option<String>,
}

fn one<T: From<u8>>() -> T {
    T::from(1)
}

fn root_level() -> Vec<u8> {
    vec![0]
}

fn budget() -> u32 {
    8192
}

fn name(key: &str) -> bool {
    (1..=63).contains(&key.len()) &&
        key.bytes().enumerate().all(|(i, c)| {
            c.is_ascii_alphabetic() ||
                (i > 0 && (c.is_ascii_digit() || c == b'_'))
        })
}

fn scalar(value: f64) -> bool {
    value.abs() <= 9_007_199_254_740_991.
}

fn metric(key: &str) -> bool {
    (1..=256).contains(&key.len()) &&
        key.bytes().enumerate().all(|(i, c)| {
            c.is_ascii_alphabetic() ||
                c == b'_' ||
                (i > 0 && (c.is_ascii_digit() || c == b'.'))
        })
}

fn node(key: &str) -> bool {
    key.len() == 32 &&
        key.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

impl Variable {
    fn bounded(&self, value: f64) -> bool {
        scalar(value) &&
            self.min.is_none_or(|n| value >= n) &&
            self.max.is_none_or(|n| value <= n)
    }

    fn valid(&self, features: &BTreeSet<&str>) -> bool {
        name(&self.name) &&
            match (self.min, self.max) {
                (Some(lo), Some(hi)) => scalar(lo) && scalar(hi) && lo <= hi,
                (None, None) => !self.mutable,
                _ => false,
            } &&
            scalar(self.spread) &&
            self.spread >= 0. &&
            match (&self.value, &self.field, &self.metric) {
                (Some(value), None, None) => self.bounded(*value),
                (None, Some(field), None) => features.contains(field.as_str()),
                (None, None, Some(key)) => metric(key),
                _ => false,
            }
    }
}

impl Plan {
    fn has(&self, key: &str) -> bool {
        self.variables.iter().any(|v| v.name == key)
    }

    fn condition(&self, c: &Condition) -> bool {
        self.has(&c.variable) &&
            matches!(c.op.as_str(), "le" | "ge") &&
            scalar(c.threshold)
    }

    fn validate(&self, features: &BTreeSet<&str>) -> Result<()> {
        ensure!(
            self.version == 1 &&
                self.seed <= 2_147_483_647 &&
                (1..=96).contains(&self.horizon) &&
                (1..=1024).contains(&self.replications) &&
                (1..=8).contains(&self.workers) &&
                (1..=262_144).contains(&self.budget),
            "invalid_scenario_bounds"
        );
        let mut names = BTreeSet::new();
        ensure!(
            (1..=32).contains(&self.variables.len()) &&
                self.variables
                    .iter()
                    .all(|v| v.valid(features) && names.insert(&v.name)),
            "invalid_scenario_variable"
        );
        let mut ids = BTreeSet::new();
        ensure!(
            (1..=12).contains(&self.stages.len()) &&
                self.stages.iter().all(|s| name(&s.id) &&
                    ids.insert(&s.id) &&
                    name(&s.method) &&
                    (1..=64).contains(&s.version.chars().count()) &&
                    (1..=32).contains(&s.inputs.len()) &&
                    (1..=32).contains(&s.outputs.len()) &&
                    s.outputs.values().collect::<BTreeSet<_>>().len() ==
                        s.outputs.len() &&
                    s.inputs
                        .keys()
                        .chain(s.outputs.keys())
                        .all(|key| name(key)) &&
                    s.inputs
                        .values()
                        .chain(s.outputs.values())
                        .all(|v| self.has(v)) &&
                    s.options.len() <= 32 &&
                    s.options.keys().all(|k| name(k))),
            "invalid_scenario_stage"
        );
        ensure!(
            (1..=8).contains(&self.observe.len()) &&
                self.observe.iter().all(|v| self.has(v)) &&
                self.observe.iter().collect::<BTreeSet<_>>().len() ==
                    self.observe.len() &&
                self.target.as_ref().is_none_or(|c| self.condition(c) &&
                    self.observe.contains(&c.variable)),
            "invalid_scenario_observation"
        );
        ensure!(
            (1..=13).contains(&self.levels.len()) &&
                self.levels.iter().all(|n| *n <= 12) &&
                self.levels.iter().collect::<BTreeSet<_>>().len() ==
                    self.levels.len() &&
                self.links.len() <= 32 &&
                self.links.iter().all(|l| node(&l.source) &&
                    l.source != l.target &&
                    node(&l.target) &&
                    self.has(&l.variable) &&
                    self.has(&l.into) &&
                    scalar(l.weight)),
            "invalid_scenario_scope"
        );
        if let Some(problem) = &self.optimization {
            problem.validate(self)?;
        }
        Ok(())
    }

    fn check_variants(&self, variants: &[Variant]) -> Result<()> {
        let mut names = BTreeSet::from(["reference"]);
        ensure!(
            (1..=8).contains(&variants.len()) &&
                (1..=12).contains(&self.stages.len()) &&
                u64::from(self.budget) >=
                    u64::from(self.replications) *
                        u64::from(self.horizon) *
                        u64::try_from(self.stages.len())? *
                        u64::try_from(1 + variants.len())?,
            "invalid_scenario_budget"
        );
        for arm in variants {
            ensure!(
                name(&arm.name) &&
                    names.insert(&arm.name) &&
                    (1..=16).contains(&arm.changes.len()),
                "invalid_scenario_variant"
            );
            self.check_changes(&arm.changes)?;
        }
        Ok(())
    }

    fn check_changes(&self, changes: &[Change]) -> Result<()> {
        for (i, change) in changes.iter().enumerate() {
            let at = change.at.unwrap_or(1);
            let until = change.until.unwrap_or(self.horizon);
            ensure!(
                at >= 1 &&
                    until <= self.horizon &&
                    at <= until &&
                    change.node.as_deref().is_none_or(node) &&
                    change.when.as_ref().is_none_or(|c| self.condition(c)) &&
                    self.variables
                        .iter()
                        .any(|v| v.name == change.variable &&
                            v.mutable &&
                            v.bounded(change.value)),
                "invalid_scenario_change"
            );
            ensure!(
                !changes.iter().take(i).any(|other| other.variable ==
                    change.variable &&
                    (other.node.is_none() ||
                        change.node.is_none() ||
                        other.node == change.node) &&
                    other.at.unwrap_or(1) <= until &&
                    at <= other.until.unwrap_or(self.horizon)),
                "overlapping_scenario_change"
            );
        }
        Ok(())
    }
}

/// Check replacement arms against a trusted, published scenario contract.
///
/// # Errors
/// Returns an error for extra controls, out-of-domain interventions or
/// a request exceeding the plan's minimum execution budget.
pub fn validate_scenario_replay(plan: &Value, replay: &Value) -> Result<()> {
    #[derive(Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Replay {
        variants: Vec<Variant>,
    }
    let published =
        Plan::deserialize(plan).context("missing_published_scenario")?;
    let replay =
        Replay::deserialize(replay).context("invalid_scenario_replay")?;
    published.check_variants(&replay.variants)
}

/// Match a signed execution to its published program after normalizing
/// optional defaults and numeric representations. Only arms can change.
///
/// # Errors
/// Rejects invalid interventions and any drift in the scientific program.
pub fn validate_scenario_result(plan: &Value, executed: &Value) -> Result<()> {
    check_program(plan, executed)?;
    Ok(())
}

/// Bind a signed simulation and its optional search evidence to publication.
///
/// # Errors
/// Rejects plan drift, missing or extraneous searches, malformed evidence
/// coordinates and unvalidated stochastic recommendations.
pub fn validate_scenario_record(plan: &Value, record: &Value) -> Result<()> {
    let published = check_program(
        plan,
        record.get("plan").context("missing_scenario_plan")?,
    )?;
    match (published.optimization, record.get("optimization")) {
        (None, None) => Ok(()),
        (Some(problem), Some(value)) => {
            problem.check_evidence(value, published.budget)
        },
        _ => anyhow::bail!("unbound_optimization"),
    }
}

fn check_program(plan: &Value, executed: &Value) -> Result<Plan> {
    let mut published =
        Plan::deserialize(plan).context("missing_published_scenario")?;
    let mut actual =
        Plan::deserialize(executed).context("invalid_scenario_result")?;
    published.check_variants(&actual.variants)?;
    actual.variants.clear();
    published.variants.clear();
    ensure!(actual == published, "scenario_program_mismatch");
    Ok(published)
}
