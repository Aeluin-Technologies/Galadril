//! A published search may only explore a finite subset of the scenario's
//! existing intervention rights. The worker binds solver capabilities and
//! checks the actual cost of scopes, simulation methods and replicas.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use super::{Change, Condition, Plan, name, node, one, scalar};

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub(super) struct Problem {
    version: u8,
    #[serde(default = "solver")]
    solver: String,
    #[serde(default = "solver_version")]
    solver_version: String,
    #[serde(default = "batch")]
    batch: u8,
    #[serde(default = "evaluations")]
    evaluations: u8,
    #[serde(default)]
    validation: u16,
    decisions: Vec<Decision>,
    objectives: Vec<Objective>,
    #[serde(default)]
    constraints: Vec<Constraint>,
    cost_limit: Option<f64>,
}

fn solver() -> String {
    "enumerate".into()
}
fn solver_version() -> String {
    "1".into()
}
fn batch() -> u8 {
    4
}
fn evaluations() -> u8 {
    16
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Decision {
    name: String,
    variable: String,
    values: Vec<f64>,
    #[serde(default)]
    costs: Vec<f64>,
    #[serde(default = "one")]
    at: u8,
    until: Option<u8>,
    when: Option<Condition>,
    node: Option<String>,
}

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Direction {
    Min,
    Max,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Objective {
    name: String,
    measure: Measure,
    direction: Direction,
    #[serde(default = "one")]
    weight: f64,
    target: Option<f64>,
}

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Comparison {
    Le,
    Ge,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Constraint {
    name: String,
    measure: Measure,
    op: Comparison,
    threshold: f64,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Success {
    op: Comparison,
    threshold: f64,
}

#[derive(Default, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Statistic {
    #[default]
    Mean,
    Min,
    Max,
    Success,
}

#[derive(Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Measure {
    metric: String,
    node: Option<String>,
    level: Option<u8>,
    tick: Option<u8>,
    #[serde(default)]
    aggregate: Statistic,
    #[serde(default)]
    statistic: Statistic,
    success: Option<Success>,
}

impl Measure {
    fn valid(&self, plan: &Plan) -> bool {
        let scoped =
            self.node.is_some() || self.level.is_some() || self.tick.is_some();
        let bound = if self.metric == "cost" {
            !scoped
        } else {
            plan.observe.contains(&self.metric) &&
                self.node.as_deref().is_none_or(node) &&
                self.level.is_none_or(|level| {
                    self.node.is_none() && plan.levels.contains(&level)
                }) &&
                self.tick.is_none_or(|t| (1..=plan.horizon).contains(&t))
        };
        bound &&
            self.aggregate != Statistic::Success &&
            (self.statistic == Statistic::Success) == self.success.is_some() &&
            self.success.as_ref().is_none_or(|s| scalar(s.threshold))
    }
}

fn cost(n: f64) -> bool {
    scalar(n) && n >= 0.
}

impl Decision {
    /// Check every grid point, then reuse the scenario's scheduling rules
    /// once per axis because its window is identical for every value.
    fn representative(&self, plan: &Plan) -> Result<Change> {
        let variable = plan
            .variables
            .iter()
            .find(|v| v.name == self.variable && v.mutable)
            .context("unbound_decision")?;
        ensure!(
            (1..=64).contains(&self.values.len()) &&
                self.values.iter().all(|v| variable.bounded(*v)) &&
                (self.costs.is_empty() ||
                    self.costs.len() == self.values.len()) &&
                self.costs.iter().all(|v| cost(*v)),
            "invalid_decision_domain"
        );
        let mut values = self.values.clone();
        values.sort_by(f64::total_cmp);
        values.dedup();
        ensure!(
            values.len() == self.values.len(),
            "duplicate_decision_value"
        );
        Ok(Change {
            variable: self.variable.clone(),
            value: values.pop().context("empty_decision")?,
            at: Some(self.at),
            until: self.until,
            when: self.when.clone(),
            node: self.node.clone(),
        })
    }
}

impl Problem {
    pub(super) fn check_evidence(
        &self,
        value: &Value,
        budget: u32,
    ) -> Result<()> {
        Evidence::deserialize(value)?.check(self, budget)
    }

    pub(super) fn validate(&self, plan: &Plan) -> Result<()> {
        ensure!(
            self.version == 1 &&
                name(&self.solver) &&
                (1..=64).contains(&self.solver_version.chars().count()) &&
                (1..=8).contains(&self.batch) &&
                (1..=64).contains(&self.evaluations) &&
                self.validation <= 1024 &&
                self.cost_limit.is_none_or(cost) &&
                !plan.observe.iter().any(|metric| metric == "cost"),
            "invalid_optimization"
        );
        self.validate_decisions(plan)?;
        let mut names = BTreeSet::new();
        ensure!(
            (1..=4).contains(&self.objectives.len()) &&
                self.objectives.iter().all(|o| name(&o.name) &&
                    names.insert(&o.name) &&
                    o.measure.valid(plan) &&
                    scalar(o.weight) &&
                    o.weight > 0. &&
                    o.target.is_none_or(
                        |t| scalar(t) && o.direction == Direction::Min
                    )),
            "invalid_objective"
        );
        names.clear();
        ensure!(
            self.constraints.len() <= 8 &&
                self.constraints.iter().all(|c| name(&c.name) &&
                    names.insert(&c.name) &&
                    c.measure.valid(plan) &&
                    scalar(c.threshold)),
            "invalid_constraint"
        );
        Ok(())
    }

    fn validate_decisions(&self, plan: &Plan) -> Result<()> {
        ensure!((1..=8).contains(&self.decisions.len()), "invalid_decisions");
        let mut names = BTreeSet::new();
        let mut changes = Vec::with_capacity(self.decisions.len());
        let mut size = 1u64;
        for decision in &self.decisions {
            ensure!(
                name(&decision.name) && names.insert(&decision.name),
                "invalid_decision_name"
            );
            changes.push(decision.representative(plan)?);
            size *= u64::try_from(decision.values.len())?;
            ensure!(size <= 1_000_000_000, "excessive_search_space");
        }
        plan.check_changes(&changes)
    }
}

#[derive(Deserialize)]
struct Identity {
    name: String,
    version: String,
}

#[derive(Deserialize)]
struct Alternative {
    id: String,
    feasible: bool,
}

#[derive(Deserialize)]
struct Evidence {
    version: u8,
    solver: Identity,
    problem: String,
    proof: String,
    cardinality: u64,
    evaluated: u64,
    work: u32,
    stochastic: bool,
    selected: Option<String>,
    candidates: Vec<Alternative>,
    frontier: Vec<String>,
    validation: Option<Alternative>,
}

fn digest(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

impl Evidence {
    fn check(&self, problem: &Problem, budget: u32) -> Result<()> {
        let size = problem.decisions.iter().try_fold(1u64, |size, d| {
            size.checked_mul(u64::try_from(d.values.len()).ok()?)
        });
        ensure!(
            self.version == 1 &&
                self.solver.name == problem.solver &&
                self.solver.version == problem.solver_version &&
                digest(&self.problem) &&
                digest(&self.proof) &&
                Some(self.cardinality) == size &&
                self.evaluated <= self.cardinality.min(64) &&
                u64::try_from(self.candidates.len())? <= self.evaluated &&
                self.work <= budget,
            "unbound_optimization_evidence"
        );
        if let Some(id) = &self.selected {
            ensure!(
                self.frontier.contains(id) &&
                    self.candidates
                        .iter()
                        .any(|c| c.id == *id && c.feasible) &&
                    (!self.stochastic ||
                        problem.validation > 0 &&
                            self.validation.as_ref().is_some_and(
                                |c| c.id == *id && c.feasible
                            )),
                "unverified_selection"
            );
        }
        Ok(())
    }
}
