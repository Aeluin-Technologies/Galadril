//! Approved templates describe projections. Only the host binds a data scope.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::process::ProcessTemplate;
use super::vocabulary::{plain_text, unique_identifiers};
use crate::domain::analytics::validate_template;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct FrontendAnalytics {
    visualizations: Vec<String>,
    dashboards: Vec<Dashboard>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Dashboard {
    id: String,
    definition: Value,
    #[serde(
        default,
        deserialize_with = "present_process",
        skip_serializing_if = "Option::is_none"
    )]
    process: Option<ProcessTemplate>,
}

fn present_process<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> std::result::Result<Option<ProcessTemplate>, D::Error> {
    ProcessTemplate::deserialize(deserializer).map(Some)
}

// The analytical validator has already bounded the depth and checked the
// semantics. Keep the stricter plugin text policy on every presentation field.
fn inert(value: &Value) -> bool {
    match value {
        Value::Array(values) => values.iter().all(inert),
        Value::Object(object) => object.values().all(inert),
        Value::String(text) => {
            plain_text(text, 512, false) &&
                !text.chars().any(|ch| {
                    matches!(ch,
                        '\u{061c}' | '\u{200e}' | '\u{200f}' |
                        '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
                    )
                })
        },
        Value::Null => false,
        Value::Bool(_) | Value::Number(_) => true,
    }
}

impl FrontendAnalytics {
    pub(super) fn validate(&self) -> Result<()> {
        let kinds: BTreeSet<_> =
            self.visualizations.iter().map(String::as_str).collect();
        ensure!(
            !kinds.is_empty() &&
                kinds.len() == self.visualizations.len() &&
                kinds.iter().all(|kind| matches!(
                    *kind,
                    "pivot" |
                        "chart" |
                        "map" |
                        "graph" |
                        "table" |
                        "slicer" |
                        "metric"
                )) &&
                (1..=8).contains(&self.dashboards.len()) &&
                unique_identifiers(
                    self.dashboards.iter().map(|item| item.id.as_str())
                ),
            "Invalid analytical catalogue"
        );
        for dashboard in &self.dashboards {
            validate_template(&dashboard.definition)?;
            if let Some(process) = &dashboard.process {
                ensure!(
                    inert(&serde_json::to_value(process)?),
                    "Invalid process text"
                );
                process.validate(&dashboard.definition)?;
            }
            ensure!(inert(&dashboard.definition), "Invalid template text");
            let widgets = dashboard
                .definition
                .get("widgets")
                .and_then(Value::as_array)
                .context("Missing widgets")?;
            ensure!(
                widgets.iter().all(|widget| {
                    widget
                        .get("kind")
                        .and_then(Value::as_str)
                        .is_some_and(|kind| kinds.contains(kind))
                }),
                "Undeclared visualization"
            );
        }
        Ok(())
    }
}
