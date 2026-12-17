//! Closed, versioned analytical plans. Registry validates references and
//! operations before persistence. Only Gateway can bind them to live data.

mod bindings;
mod selection;
#[cfg(test)]
mod tests;

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use selection::State;
use serde::Deserialize;
use serde_json::Value;

/// Validated dashboard semantics, independent of presentation and authority.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Definition {
    version: u8,
    title: String,
    group: Option<String>,
    sources: Vec<Source>,
    fields: Vec<Field>,
    measures: Vec<Measure>,
    #[serde(default)]
    relations: Vec<Relation>,
    #[serde(default)]
    hierarchies: Vec<Hierarchy>,
    widgets: Vec<Widget>,
    state: Option<State>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    id: String,
    label: String,
    grain: String,
    input: Value,
}

#[derive(Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
enum Kind {
    Text,
    Boolean,
    Decimal,
    Integer,
    Timestamp,
    Relation,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Field {
    id: String,
    source: String,
    label: String,
    kind: Kind,
    unit: Option<String>,
    #[serde(default)]
    many: bool,
    semantic: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum Operation {
    Count,
    Distinct,
    Sum,
    Mean,
    Ratio,
    Min,
    Max,
    Median,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum Role {
    Observed,
    Forecast,
    Lower,
    Upper,
    Discovery,
    Causal,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Measure {
    id: String,
    label: String,
    source: String,
    field: String,
    op: Operation,
    denominator: Option<String>,
    unit: Option<String>,
    role: Option<Role>,
    #[serde(default)]
    non_additive: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Hierarchy {
    id: String,
    label: String,
    levels: Vec<String>,
}

#[derive(Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
enum Cardinality {
    OneToOne,
    ManyToOne,
    ManyToMany,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Relation {
    id: String,
    from: String,
    to: String,
    cardinality: Cardinality,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum WidgetKind {
    Pivot,
    Chart,
    Map,
    Graph,
    Table,
    Slicer,
    Metric,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum Mode {
    Filter,
    Highlight,
    Scope,
    Independent,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Widget {
    id: String,
    title: String,
    kind: WidgetKind,
    rows: Vec<String>,
    columns: Vec<String>,
    measures: Vec<String>,
    group: Option<String>,
    #[serde(rename = "mode")]
    _mode: Option<Mode>,
    width: Option<u8>,
}

pub(crate) fn name(key: &str) -> bool {
    (1..=63).contains(&key.len()) &&
        !matches!(key, "__proto__" | "prototype" | "constructor") &&
        key.bytes().enumerate().all(|(i, b)| {
            b.is_ascii_alphabetic() ||
                b == b'_' ||
                (i > 0 && b.is_ascii_digit())
        })
}

fn plain(text: &str, limit: usize) -> bool {
    !text.trim().is_empty() &&
        text.chars().count() <= limit &&
        !text.chars().any(char::is_control)
}

fn distinct<'a>(ids: impl Iterator<Item = &'a String>) -> bool {
    let mut seen = BTreeSet::new();
    ids.into_iter().all(|id| name(id) && seen.insert(id))
}

fn numeric(field: &Field) -> bool {
    matches!(field.kind, Kind::Decimal | Kind::Integer)
}

impl Measure {
    fn check(&self, plan: &Definition) -> Result<()> {
        let field = plan.field(&self.field)?;
        ensure!(
            plain(&self.label, 120) && field.source == self.source,
            "Invalid measure grain"
        );
        ensure!(
            distinct(self.non_additive.iter()) &&
                self.non_additive.iter().all(|id| plan.field(id).is_ok()),
            "Invalid non-additive dimension"
        );
        let counted =
            matches!(self.op, Operation::Count | Operation::Distinct);
        ensure!(counted || numeric(field), "Expected scalar numeric measure");
        ensure!(
            self.denominator.is_some() == matches!(self.op, Operation::Ratio),
            "Ratio requires two operands"
        );
        let unit = if let Some(id) = &self.denominator {
            let other = plan.field(id)?;
            ensure!(
                other.source == field.source &&
                    numeric(other) &&
                    other.unit == field.unit,
                "Incompatible denominator"
            );
            Some("1")
        } else if counted {
            Some("count")
        } else {
            field.unit.as_deref()
        };
        ensure!(
            self.unit.as_deref().is_none_or(|u| Some(u) == unit),
            "Incompatible measure unit"
        );
        if matches!(self.role, Some(Role::Lower | Role::Upper)) {
            ensure!(!counted, "Invalid interval");
        }
        Ok(())
    }
}

impl Widget {
    fn check(&self, plan: &Definition) -> Result<()> {
        ensure!(
            plain(&self.title, 120) &&
                self.group.as_deref().is_none_or(name) &&
                self.width.is_none_or(|n| (1..=12).contains(&n)),
            "Invalid widget layout"
        );
        let axes = self.rows.iter().chain(&self.columns);
        ensure!(
            self.rows.len() <= 8 &&
                self.columns.len() <= 8 &&
                distinct(axes.clone()) &&
                axes.into_iter().all(|id| plan.field(id).is_ok()),
            "Invalid axes"
        );
        ensure!(
            distinct(self.measures.iter()) &&
                self.measures
                    .iter()
                    .all(|id| plan.measures.iter().any(|m| m.id == *id)),
            "Invalid measures"
        );
        let measured = !self.measures.is_empty();
        let valid = match self.kind {
            WidgetKind::Chart => !self.rows.is_empty() && measured,
            WidgetKind::Map | WidgetKind::Graph => self.rows.len() >= 2,
            WidgetKind::Metric => {
                self.rows.is_empty() && self.columns.is_empty() && measured
            },
            WidgetKind::Slicer => self.rows.len() == 1,
            WidgetKind::Table => true,
            WidgetKind::Pivot => measured,
        };
        ensure!(valid, "Invalid widget shape");
        Ok(())
    }
}

impl Definition {
    /// Iterate over verified projection requests, in declaration order.
    pub fn inputs(&self) -> impl Iterator<Item = (&str, &Value)> {
        self.sources.iter().map(|s| (s.id.as_str(), &s.input))
    }

    fn field(&self, id: &str) -> Result<&Field> {
        self.fields
            .iter()
            .find(|f| f.id == id)
            .context("Unknown field")
    }

    fn check_structure(&self, template: bool) -> Result<()> {
        ensure!(
            self.version == 1 &&
                plain(&self.title, 120) &&
                self.group.as_deref().is_none_or(name),
            "Invalid dashboard"
        );
        ensure!(
            (1..=8).contains(&self.sources.len()) &&
                distinct(self.sources.iter().map(|s| &s.id)),
            "Invalid sources"
        );
        ensure!(
            (1..=96).contains(&self.fields.len()) &&
                distinct(self.fields.iter().map(|f| &f.id)),
            "Invalid fields"
        );
        ensure!(
            (1..=32).contains(&self.measures.len()) &&
                distinct(self.measures.iter().map(|m| &m.id)),
            "Invalid measures"
        );
        ensure!(
            (1..=24).contains(&self.widgets.len()) &&
                distinct(self.widgets.iter().map(|w| &w.id)),
            "Invalid widgets"
        );
        ensure!(
            self.hierarchies.len() <= 12 &&
                distinct(self.hierarchies.iter().map(|h| &h.id)),
            "Invalid hierarchies"
        );
        ensure!(
            self.relations.len() <= 12 &&
                distinct(self.relations.iter().map(|r| &r.id)),
            "Invalid relationships"
        );
        for source in &self.sources {
            source.check(self, template)?;
        }
        for f in &self.fields {
            ensure!(
                plain(&f.label, 120) &&
                    f.semantic.as_deref().is_none_or(name) &&
                    f.unit.as_ref().is_none_or(|u| plain(u, 32)) &&
                    (!f.many || f.kind == Kind::Relation) &&
                    self.sources.iter().any(|s| s.id == f.source),
                "Invalid analytical field"
            );
        }
        for measure in &self.measures {
            measure.check(self)?;
        }
        for widget in &self.widgets {
            widget.check(self)?;
        }
        self.check_paths()?;
        if let Some(state) = &self.state {
            ensure!(!template, "Templates cannot include selections");
            state.check(self)?;
        }
        Ok(())
    }

    fn check_paths(&self) -> Result<()> {
        for h in &self.hierarchies {
            ensure!(
                plain(&h.label, 120) &&
                    (2..=8).contains(&h.levels.len()) &&
                    distinct(h.levels.iter()),
                "Invalid hierarchy"
            );
            let root =
                self.field(h.levels.first().context("Missing root")?)?;
            for id in &h.levels {
                ensure!(
                    self.field(id)?.source == root.source,
                    "Mixed hierarchy grains"
                );
            }
        }
        for r in &self.relations {
            let from = self.field(&r.from)?;
            let to = self.field(&r.to)?;
            let reference = matches!(
                (&from.kind, &to.kind),
                (Kind::Text, Kind::Relation) | (Kind::Relation, Kind::Text)
            );
            ensure!(
                from.source != to.source &&
                    (from.kind == to.kind || reference) &&
                    from.unit == to.unit,
                "Incompatible join"
            );
            ensure!(
                r.cardinality == Cardinality::ManyToMany ||
                    (!to.many && !from.many),
                "Invalid join cardinality"
            );
        }
        Ok(())
    }
}

fn contains_null(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Array(values) => values.iter().any(contains_null),
        Value::Object(object) => object.values().any(contains_null),
        _ => false,
    }
}

fn decode(value: &Value, template: bool) -> Result<Definition> {
    ensure!(
        serde_json::to_vec(value)?.len() <= 131_072,
        "Dashboard too large"
    );
    ensure!(!contains_null(value), "Omit absent dashboard options");
    let plan = Definition::deserialize(value)?;
    plan.check_structure(template)?;
    Ok(plan)
}

/// Parse and validate a dashboard before authorizing any projections.
///
/// # Errors
/// Returns an error on unsupported versions, operators or inconsistent
/// references.
pub fn parse_definition(value: &Value) -> Result<Definition> {
    decode(value, false)
}

/// Validate a dashboard for persistence.
///
/// # Errors
/// Returns an error on invalid selectors, dashboard structure or saved state.
pub fn validate_definition(value: &Value) -> Result<()> {
    parse_definition(value).map(drop)
}

/// Validate a plugin template, which cannot prescribe object identities.
///
/// # Errors
/// Returns an error on concrete selectors, state or invalid semantics.
pub fn validate_template(value: &Value) -> Result<()> {
    decode(value, true).map(drop)
}
