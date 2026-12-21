//! Release a bounded row projection solely under a live browser principal.
//! Ordinals are valid only within the returned projection fingerprint.

mod admission;
pub(super) mod study;
#[cfg(test)]
mod tests;

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::{StoredSource, column, validate_selection};
use crate::application::usecases::gol::GolSymbol;

#[derive(Clone, PartialEq, Eq)]
struct Pin {
    symbol: String,
    revision: String,
    generation: String,
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Causal {
    Causal {
        ids: Vec<String>,
        run: Option<String>,
        fields: Vec<String>,
    },
}

enum Source {
    Stored(StoredSource),
    Analysis(Causal),
}

struct Selection {
    source: Source,
    symbol: Option<String>,
    revision: Option<String>,
}

fn name(key: &str) -> bool {
    (1..=63).contains(&key.len()) &&
        !matches!(key, "__proto__" | "prototype" | "constructor") &&
        key.bytes().enumerate().all(|(i, b)| {
            b.is_ascii_alphabetic() ||
                b == b'_' ||
                (i > 0 && b.is_ascii_digit())
        })
}

fn validate_columns(fields: &[String]) -> Result<()> {
    let mut names = BTreeSet::new();
    for field in fields {
        let (alias, selector) = column(field);
        ensure!(
            name(alias) &&
                names.insert(alias) &&
                !selector.is_empty() &&
                selector.bytes().all(|b| b.is_ascii_alphanumeric() ||
                    matches!(b, b'_' | b'.' | b'@' | b'-')),
            "Invalid analytical column"
        );
    }
    Ok(())
}

impl Selection {
    fn parse(value: &Value) -> Result<Self> {
        let mut input = value.as_object().context("Source required")?.clone();
        let mut take = |key: &str| -> Result<Option<String>> {
            input
                .remove(key)
                .map(|v| {
                    Ok(v.as_str()
                        .filter(|s| {
                            (1..=512).contains(&s.len()) &&
                                !s.chars().any(char::is_control)
                        })
                        .context("Invalid source pin")?
                        .to_owned())
                })
                .transpose()
        };
        let symbol = take("symbol")?;
        let revision = take("revision")?;
        let source =
            if input.get("kind").and_then(Value::as_str) == Some("causal") {
                galadril_registry::analytics::validate_study(value)?;
                Source::Analysis(serde_json::from_value(Value::Object(input))?)
            } else {
                Source::Stored(serde_json::from_value(Value::Object(input))?)
            };
        let (ids, fields) = match &source {
            Source::Analysis(Causal::Causal { ids, fields, .. }) |
            Source::Stored(
                StoredSource::Events { ids, fields, .. } |
                StoredSource::History { ids, fields, .. } |
                StoredSource::Instances { ids, fields, .. },
            ) => (ids.as_slice(), fields),
            Source::Stored(StoredSource::Pipeline { run, fields, .. }) => {
                (std::slice::from_ref(run), fields)
            },
        };
        validate_selection(ids, fields)?;
        ensure!(ids.iter().all(|id| !id.contains("://")), "Invalid selector");
        validate_columns(fields)?;
        Ok(Self {
            source,
            symbol,
            revision,
        })
    }

    fn check(&self, pin: &Pin) -> Result<()> {
        ensure!(
            self.symbol.as_ref().is_none_or(|s| s == &pin.symbol) &&
                self.revision.as_ref().is_none_or(|r| r == &pin.revision),
            "Stale selection"
        );
        Ok(())
    }
}

#[derive(Default)]
struct Projection {
    pin: Option<Pin>,
    // Hash only admitted coordinates. Never fingerprint unreadable values.
    evidence: Vec<Value>,
    ids: Vec<String>,
    rows: Vec<Value>,
    types: BTreeMap<String, String>,
    bytes: usize,
}

fn normalize(row: &mut Value) -> Result<()> {
    let object = row.as_object_mut().context("Expected row")?;
    ensure!((1..=32).contains(&object.len()), "Unsupported width");
    for value in object.values_mut() {
        match value {
            Value::Null | Value::Bool(_) => {},
            Value::Number(n) => *value = Value::String(n.to_string()),
            Value::String(s) if s.len() <= 4096 => {},
            Value::Array(values)
                if values.len() <= 64 &&
                    values.iter().all(|v| {
                        v.as_str().is_some_and(|s| s.len() <= 512)
                    }) => {},
            _ => anyhow::bail!("Unsupported analytical value"),
        }
    }
    Ok(())
}

impl Projection {
    fn bind(&mut self, pin: Pin) -> Result<()> {
        if let Some(first) = &self.pin {
            ensure!(first == &pin, "Mixed analytical definitions");
        } else {
            self.pin = Some(pin);
        }
        Ok(())
    }

    fn push(&mut self, id: &str, mut row: Value) -> Result<()> {
        ensure!(self.rows.len() < 512, "Analytical row limit");
        for (alias, value) in row.as_object().context("Expected row")? {
            if value.is_array() {
                ensure!(
                    self.types.get(alias).is_some_and(|ty| {
                        let item = ty
                            .strip_prefix("Option<")
                            .and_then(|inner| inner.strip_suffix('>'))
                            .unwrap_or(ty);
                        item.starts_with("List<Ref<") && item.ends_with(">>")
                    }),
                    "Only relation lists are supported"
                );
            }
        }
        normalize(&mut row)?;
        self.bytes += id.len() + serde_json::to_vec(&row)?.len();
        ensure!(self.bytes <= 1_048_576, "Analytical byte limit");
        self.ids.push(id.to_owned());
        self.rows.push(row);
        Ok(())
    }

    fn schema(
        &mut self,
        symbol: &GolSymbol,
        fields: &[String],
        instance: bool,
    ) -> Result<()> {
        for field in fields {
            let (alias, selector) = column(field);
            let ty = match selector {
                "@id" if instance && symbol.kind == "entity" => {
                    format!("Ref<{}>", symbol.key)
                },
                "@id" => "String".into(),
                _ => {
                    let source = if selector == "@event_ms" {
                        "event_time"
                    } else {
                        selector
                    };
                    let property = symbol
                        .properties
                        .iter()
                        .find(|p| p.name == source)
                        .context("Field metadata unavailable")?;
                    if selector == "@event_ms" {
                        "I64".into()
                    } else {
                        property.type_name.clone()
                    }
                },
            };
            self.types.insert(alias.to_owned(), ty);
        }
        Ok(())
    }

    fn derived(
        &mut self,
        id: &str,
        fields: &[String],
        mut row: Value,
        causal: bool,
    ) -> Result<()> {
        for field in fields {
            let (alias, selector) = column(field);
            if selector == "@id" {
                row.as_object_mut()
                    .context("Missing row")?
                    .insert(alias.to_owned(), json!(id));
            }
            let value = row.get(alias).context("Missing value")?;
            let ty = match selector {
                "@tick" | "@observed_ms" => "I64",
                "causal_links" | "validated_effects" | "observation_count"
                    if causal =>
                {
                    "U64"
                },
                "@study.scale" | "@study.lag" | "@study.samples" if causal => {
                    "U64"
                },
                "@study.value" | "@study.lower" | "@study.upper" |
                "@study.probability"
                    if causal =>
                {
                    "Option<F64>"
                },
                "@estimate.p_value" |
                "@estimate.q_value" |
                "@finding.p_value" |
                "@finding.adjusted_p" |
                "@finding.probability" => {
                    ensure!(
                        value.is_null() || value.is_number(),
                        "Invalid probability"
                    );
                    "Option<F64>"
                },
                _ if selector.starts_with("@table.") && value.is_i64() => {
                    "I64"
                },
                _ if value.is_boolean() => "Bool",
                _ if value.is_number() => "F64",
                _ if value.is_string() => "String",
                _ => anyhow::bail!("Unsupported derived value"),
            };
            let first = self
                .types
                .entry(alias.to_owned())
                .or_insert_with(|| ty.to_owned());
            ensure!(first == ty, "Inconsistent analytical type");
        }
        self.push(id, row)
    }

    fn finish(
        self,
        selection: &Selection,
        tenant: &str,
        request: &Value,
    ) -> Result<Value> {
        let pin = self.pin.context("Missing source")?;
        selection.check(&pin)?;
        ensure!(
            !self.rows.is_empty() && self.rows.len() == self.ids.len(),
            "Incomplete projection"
        );
        let mut output = json!({"rows":self.rows,"ids":self.ids,"symbol":pin.symbol,"revision":pin.revision,"generation":pin.generation,"types":self.types});
        let digest = Sha256::digest(serde_json::to_vec(&(
            "galadril-analytics-v1",
            tenant,
            request,
            self.evidence,
            &output,
        ))?);
        output
            .as_object_mut()
            .context("Invalid snapshot")?
            .insert("snapshot".into(), json!(format!("{digest:x}")));
        Ok(output)
    }
}

/// A summary is one row. Repeating it on every estimate would multiply counts.
fn estimates(summary: &Value, fields: &[String]) -> Result<Vec<Value>> {
    let detailed =
        fields.iter().any(|f| column(f).1.starts_with("@estimate."));
    let records = if detailed {
        summary
            .get("root_estimates")
            .and_then(Value::as_array)
            .filter(|v| !v.is_empty())
            .context("Missing estimates")?
            .as_slice()
    } else {
        std::slice::from_ref(summary)
    };
    records
        .iter()
        .map(|record| {
            let mut row = serde_json::Map::new();
            for field in fields {
                let (alias, selector) = column(field);
                if selector == "@id" {
                    continue;
                }
                let key = if detailed {
                    selector
                        .strip_prefix("@estimate.")
                        .filter(|k| {
                            matches!(
                                *k,
                                "effect_size" |
                                    "confidence_score" |
                                    "time_lag_seconds" |
                                    "p_value" |
                                    "q_value" |
                                    "stability" |
                                    "supports_counterfactual"
                            )
                        })
                        .context("Invalid estimate")?
                } else {
                    ensure!(
                        matches!(
                            selector,
                            "observation_count" |
                                "causal_links" |
                                "validated_effects" |
                                "counterfactual_ready"
                        ),
                        "Invalid summary"
                    );
                    selector
                };
                row.insert(
                    alias.to_owned(),
                    record.get(key).context("Missing estimate")?.clone(),
                );
            }
            Ok(Value::Object(row))
        })
        .collect()
}

fn select_rows(
    projection: &Value,
    admitted: &[Value],
    digest: &str,
    indices: &[usize],
    fields: &[String],
) -> Result<Vec<Value>> {
    ensure!(
        digest.len() == 64 &&
            projection.get("snapshot").and_then(Value::as_str) ==
                Some(digest),
        "Stale analytical selection"
    );
    let rows = projection
        .get("rows")
        .and_then(Value::as_array)
        .context("Missing approved rows")?;
    ensure!(
        rows.len() == admitted.len() &&
            (1..=rows.len()).contains(&indices.len()) &&
            indices.iter().collect::<BTreeSet<_>>().len() == indices.len(),
        "Invalid analytical coordinates"
    );
    ensure!(
        (1..=32).contains(&fields.len()) &&
            fields.iter().all(|field| name(column(field).1)),
        "Invalid model projection"
    );
    validate_columns(fields)?;
    for (row, expected) in admitted.iter().zip(rows) {
        let mut normalized = row.clone();
        normalize(&mut normalized)?;
        ensure!(&normalized == expected, "Stale model input");
    }
    indices
        .iter()
        .map(|&index| {
            super::project(
                admitted.get(index).context("Unavailable selection")?,
                fields,
            )
        })
        .collect()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelWire {
    input: Value,
    snapshot: String,
    indices: Vec<usize>,
    fields: Vec<String>,
}

/// A structurally checked request, still awaiting both live admissions.
#[derive(Deserialize)]
#[serde(try_from = "ModelWire")]
pub(in crate::application::usecases::gol::host) struct ModelInput {
    wire: ModelWire,
    source: StoredSource,
}

impl TryFrom<ModelWire> for ModelInput {
    type Error = anyhow::Error;

    fn try_from(wire: ModelWire) -> Result<Self> {
        let Source::Stored(source) = Selection::parse(&wire.input)?.source
        else {
            anyhow::bail!("Causal model transfer unavailable")
        };
        ensure!(
            wire.snapshot.len() == 64 &&
                wire.snapshot.bytes().all(
                    |v| v.is_ascii_hexdigit() && !v.is_ascii_uppercase()
                ) &&
                (1..=512).contains(&wire.indices.len()) &&
                wire.indices.iter().all(|&index| index < 512) &&
                wire.indices.iter().collect::<BTreeSet<_>>().len() ==
                    wire.indices.len(),
            "Invalid analytical coordinates"
        );
        validate_columns(&wire.fields)?;
        ensure!(
            (1..=32).contains(&wire.fields.len()) &&
                wire.fields.iter().all(|field| name(column(field).1)),
            "Invalid model fields"
        );
        Ok(Self { wire, source })
    }
}

impl super::GolService {
    /// A snapshot is an ordinal fence, never a capability. Reopen every
    /// model input, retain its dependencies and require a matching live read.
    pub(in crate::application::usecases::gol::host) async fn selected_analytical_rows(
        &self,
        worker: &super::Worker,
        request: &ModelInput,
        isolated: bool,
    ) -> Result<Vec<Value>> {
        let wire = &request.wire;
        let admitted =
            self.stored_rows(worker, &request.source, isolated).await?;
        let actor = &worker.admission.actor;
        let projection = self
            .analytical_rows(
                (&actor.tenant, &actor.subject_id),
                &worker.current_facts(),
                &wire.input,
            )
            .await?;
        select_rows(
            &projection,
            &admitted,
            &wire.snapshot,
            &wire.indices,
            &wire.fields,
        )
    }
}
