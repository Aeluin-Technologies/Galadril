//! Model-independent wire invariants shared with the inference SDK.
//! The admitted worker checks model capabilities and visible GOL properties.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::Value;

use crate::domain::source_schema::{valid_name, valid_sha256};

const MAX_TICK_EXTENT: u64 = 1 << 53;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Observation<'a> {
    pipeline: &'a str,
    step: &'a str,
    revision: &'a str,
    run_id: &'a str,
    node: &'a str,
    alias: &'a str,
    tick_unit: &'a str,
}

/// Validate a deployed observation selector without resolving a live grant.
///
/// # Errors
/// Rejects mutable coordinates, malformed paths and ambiguous feature names.
pub(super) fn validate_observation(value: &Value) -> Result<()> {
    let input =
        Observation::deserialize(value).context("invalid_partition_input")?;
    ensure!(
        value.is_object() &&
            [input.pipeline, input.step, input.revision]
                .into_iter()
                .all(|id| {
                    (1..=128).contains(&id.len()) &&
                        id == id.trim() &&
                        !id.chars().any(char::is_control)
                }) &&
            valid_sha256(input.run_id) &&
            input.node.len() == 32 &&
            input
                .node
                .bytes()
                .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f')) &&
            valid_name(input.alias) &&
            input.alias.len() <= 63 &&
            matches!(input.tick_unit, "s" | "ms" | "ns"),
        "invalid_partition_input"
    );
    Ok(())
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Category,
    Relation,
    Hierarchy,
    Time,
    Grid,
    H3,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Axis<'a> {
    kind: Kind,
    field: &'a str,
    longitude: Option<&'a str>,
    resolution: Option<u8>,
    width: Option<u64>,
    stride: Option<u64>,
}

fn field_name(name: &str) -> bool {
    name.len() <= 128 && valid_name(name)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Forecast<'a> {
    tick: &'a str,
    horizon: u16,
    step: u64,
}

fn forecast(value: &Value) -> bool {
    value.is_null() ||
        (value.is_object() &&
            Forecast::deserialize(value).is_ok_and(|spec| {
                field_name(spec.tick) &&
                    (1..=512).contains(&spec.horizon) &&
                    (1..=MAX_TICK_EXTENT).contains(&spec.step)
            }))
}

impl Axis<'_> {
    fn valid(&self) -> bool {
        if !field_name(self.field) ||
            self.longitude
                .is_some_and(|x| x == self.field || !field_name(x)) ||
            self.longitude.is_some() !=
                matches!(self.kind, Kind::H3 | Kind::Grid) ||
            self.resolution.is_some() != matches!(self.kind, Kind::H3) ||
            self.resolution.is_some_and(|level| level > 15) ||
            self.width.is_some() !=
                matches!(self.kind, Kind::Time | Kind::Grid) ||
            self.width.is_some_and(|width| {
                !(1..=MAX_TICK_EXTENT).contains(&width)
            })
        {
            return false;
        }
        match (self.stride, self.width) {
            (None, _) => true,
            (Some(stride), Some(width)) if matches!(self.kind, Kind::Time) => {
                stride > 0 && stride <= width && width.div_ceil(stride) <= 16
            },
            _ => false,
        }
    }
}

fn bounded(value: &Value, key: &str, max: u64) -> bool {
    value
        .get(key)
        .is_none_or(|v| v.as_u64().is_some_and(|n| (1..=max).contains(&n)))
}

fn policy(value: &Value) -> bool {
    value.as_object().is_some_and(|fields| {
        fields.iter().all(|(name, score)| match name.as_str() {
            "min_samples" => bounded(value, name, 16_384),
            "heterogeneity" | "uncertainty" | "loss" | "interval_width" => {
                score.is_null() ||
                    score
                        .as_f64()
                        .is_some_and(|n| n.is_finite() && n >= 0.0)
            },
            _ => false,
        })
    })
}

fn overrides(value: &Value) -> bool {
    value.as_object().is_some_and(|entries| {
        entries.len() <= 128 &&
            entries.iter().all(|(key, action)| {
                key.len() == 32 &&
                    key.bytes().all(
                        |byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'),
                    ) &&
                    matches!(
                        action.as_str(),
                        Some("split" | "keep" | "merge")
                    )
            })
    })
}

/// Check a plan before a binding can be published.
///
/// # Errors
/// Rejects unsupported parameters, malformed axes or invalid quotas.
pub(super) fn validate(plan: &Value) -> Result<()> {
    let fields = plan.as_object().context("invalid_partition_plan")?;
    let version = super::required_string(plan, "version", "partition")?;
    ensure!(
        fields.keys().all(|name| matches!(
            name.as_str(),
            "version" |
                "features" |
                "axes" |
                "crossed" |
                "forecast" |
                "workers" |
                "batch" |
                "budget" |
                "policy" |
                "overrides"
        )) && version.chars().count() <= 256,
        "invalid_partition_plan"
    );
    let features = plan
        .get("features")
        .and_then(Value::as_array)
        .context("invalid_partition_features")?;
    let mut names = BTreeSet::new();
    ensure!(
        (1..=32).contains(&features.len()) &&
            features.iter().all(|feature| {
                feature
                    .as_str()
                    .is_some_and(|name| field_name(name) && names.insert(name))
            }),
        "invalid_partition_features"
    );
    let axes = plan
        .get("axes")
        .and_then(Value::as_array)
        .context("invalid_partition_axes")?;
    ensure!(
        (1..=12).contains(&axes.len()) &&
            plan.get("crossed").is_none_or(|value| {
                value
                    .as_bool()
                    .is_some_and(|crossed| !crossed || axes.len() >= 2)
            }) &&
            axes.iter().all(|axis| axis
                .get("kind")
                .is_some_and(Value::is_string) &&
                Axis::deserialize(axis)
                    .is_ok_and(|value| value.valid())),
        "invalid_partition_axes"
    );
    ensure!(
        plan.get("forecast").is_none_or(forecast),
        "invalid_partition_forecast"
    );
    ensure!(
        bounded(plan, "workers", 8) &&
            bounded(plan, "batch", 64) &&
            bounded(plan, "budget", 512) &&
            plan.get("policy").is_none_or(policy) &&
            plan.get("overrides").is_none_or(overrides),
        "invalid_partition_policy"
    );
    Ok(())
}
