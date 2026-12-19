//! Optional inert method metadata on a versioned analytical template.
//! The operator controls executable installation and live source binding.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::domain::analytics::name;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ProcessTemplate {
    method: String,
    version: String,
    roles: Vec<Role>,
    parameters: BTreeMap<String, Value>,
    transitions: Vec<Transition>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Role {
    role: String,
    field: String,
    optional: bool,
}

#[derive(Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
struct Transition {
    source: String,
    target: String,
}

fn version(value: &str) -> bool {
    let mut parts = value.split('.');
    parts.clone().count() == 3 &&
        parts.all(|part| {
            (1..=6).contains(&part.len()) &&
                part.bytes().all(|b| b.is_ascii_digit())
        })
}

fn parameter(key: &str, value: &Value) -> bool {
    name(key) &&
        !matches!(key, "optional" | "expected") &&
        match value {
            Value::String(text) => text.chars().count() <= 128,
            Value::Number(number) => number
                .as_f64()
                .is_some_and(|v| v.abs() <= 9_007_199_254_740_991.0),
            Value::Bool(_) => true,
            _ => false,
        }
}

fn projects_table(definition: &Value) -> bool {
    definition
        .get("sources")
        .and_then(Value::as_array)
        .is_some_and(|sources| {
            sources.iter().any(|source| {
                source
                    .pointer("/input/fields")
                    .and_then(Value::as_array)
                    .is_some_and(|columns| {
                        columns.iter().any(|column| {
                            column
                                .as_str()
                                .is_some_and(|s| s.contains("=@table."))
                        })
                    })
            })
        })
}

impl ProcessTemplate {
    fn optional_roles(&self) -> Result<usize> {
        let mut roles = BTreeSet::new();
        let mut fields = BTreeSet::new();
        let mut optional = 0;
        ensure!((1..=32).contains(&self.roles.len()), "Invalid role count");
        for item in &self.roles {
            ensure!(
                name(&item.role) &&
                    name(&item.field) &&
                    roles.insert(&item.role) &&
                    fields.insert(&item.field),
                "Invalid process binding"
            );
            if item.optional {
                optional += item.role.len() + 1;
            } else {
                ensure!(optional == 0, "Required fields must come first");
            }
        }
        ensure!(
            self.roles.iter().any(|r| !r.optional) && optional <= 129,
            "Invalid optional role list"
        );
        Ok(usize::from(optional > 0))
    }

    fn expected(&self) -> Result<usize> {
        ensure!(self.transitions.len() <= 32, "Too many transitions");
        let mut seen = BTreeSet::new();
        let mut length = 0;
        for pair in &self.transitions {
            ensure!(seen.insert(pair), "Repeated transition");
            for label in [&pair.source, &pair.target] {
                let size = label.chars().count();
                ensure!(
                    size <= 120 &&
                        label.trim() == label &&
                        !label.contains(','),
                    "Invalid activity"
                );
                length += size + 1;
            }
        }
        ensure!(
            length <= 129,
            "Expected transitions exceed the discovery budget"
        );
        Ok(usize::from(!seen.is_empty()))
    }

    pub(super) fn validate(&self, definition: &Value) -> Result<()> {
        ensure!(
            self.method.len() <= 128 &&
                self.method.contains('.') &&
                self.method.split('.').all(name) &&
                version(&self.version),
            "Invalid method identity"
        );
        ensure!(projects_table(definition), "Invalid process template");
        let count = self.parameters.len() +
            self.optional_roles()? +
            self.expected()?;
        ensure!(
            count <= 16 &&
                self.parameters
                    .iter()
                    .all(|(key, value)| parameter(key, value)),
            "Invalid process settings"
        );
        Ok(())
    }
}
