//! Request-local projection plan and transfer coordinates.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use galadril_registry::analytics::{Definition, parse_definition};
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

pub(super) struct Plan {
    pub definition: Value,
    pub semantics: Definition,
}

pub(super) struct Snapshot {
    pub key: String,
    pub sources: BTreeMap<String, Value>,
    pub current: bool,
    pins: BTreeMap<String, (String, usize)>,
}

impl Plan {
    pub fn parse(raw: &str) -> Result<Self> {
        ensure!(raw.len() <= 131_072, "Oversized dashboard");
        let definition = serde_json::from_str(raw)?;
        let semantics = parse_definition(&definition)?;
        Ok(Self {
            definition,
            semantics,
        })
    }

    pub fn bind(&self, sources: BTreeMap<String, Value>) -> Result<Snapshot> {
        self.semantics.check_bindings(&sources)?;
        let mut bytes = 0;
        let mut pins = BTreeMap::new();
        let mut generations = BTreeMap::new();
        for (id, source) in &sources {
            bytes += serde_json::to_vec(source)?.len();
            ensure!(bytes <= 2_097_152, "Oversized projections");
            let value = |key: &str| {
                source
                    .get(key)
                    .and_then(Value::as_str)
                    .context("Missing evidence")
            };
            let generation = value("generation")?;
            if let Some(first) =
                generations.insert(value("symbol")?, generation)
            {
                ensure!(first == generation, "Mixed symbol generations");
            }
            let count = source
                .get("rows")
                .and_then(Value::as_array)
                .context("Missing rows")?
                .len();
            pins.insert(id.clone(), (value("snapshot")?.to_owned(), count));
        }
        let current = self.semantics.current_state(&pins);
        // Ordinals depend on source bindings, not the current drill or layout.
        let digest = Sha256::digest(serde_json::to_vec(&(
            "galadril-projections-v1",
            &pins,
            self.definition.get("fields"),
        ))?);
        Ok(Snapshot {
            key: format!("{digest:x}"),
            sources,
            current,
            pins,
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Selection {
    source: String,
    indices: Vec<usize>,
    fields: Option<Vec<String>>,
}

impl Snapshot {
    pub fn delta(mut self, known: Option<&str>) -> Result<Value> {
        if let Some(encoded) = known {
            ensure!(encoded.len() <= 2048, "Invalid watermark");
            let known: BTreeMap<String, String> =
                serde_json::from_str(encoded)?;
            ensure!(known.len() <= 8, "Too many watermarks");
            self.sources.retain(|id, _| {
                self.pins
                    .get(id)
                    .is_none_or(|(pin, _)| known.get(id) != Some(pin))
            });
        }
        Ok(json!({"snapshot":self.key,"sources":self.sources}))
    }

    pub fn scope(
        &self,
        plan: &Plan,
        key: &str,
        selection: &str,
    ) -> Result<Value> {
        ensure!(
            key == self.key && selection.len() <= 32768,
            "Stale or oversized scope"
        );
        let requests: Vec<Selection> = serde_json::from_str(selection)?;
        ensure!((1..=8).contains(&requests.len()), "Invalid scope");
        let mut seen = BTreeSet::new();
        let mut inputs = Vec::with_capacity(requests.len());
        for request in &requests {
            ensure!(seen.insert(&request.source), "Repeated source");
            let (_, input) = plan
                .semantics
                .inputs()
                .find(|(id, _)| *id == request.source)
                .context("Unknown source")?;
            ensure!(
                input.get("kind").and_then(Value::as_str) != Some("causal"),
                "Unsupported transfer"
            );
            let (snapshot, size) =
                self.pins.get(&request.source).context("Unknown pin")?;
            let indices = &request.indices;
            ensure!(
                !indices.is_empty() &&
                    indices.iter().all(|i| i < size) &&
                    indices.iter().collect::<BTreeSet<_>>().len() ==
                        indices.len(),
                "Invalid coordinates"
            );
            let fields = request.columns(input)?;
            inputs.push(json!({"kind":"analytical","input":input,"snapshot":snapshot,"indices":indices,"fields":fields}));
        }
        ensure!(
            serde_json::to_vec(&inputs)?.len() <= 30_720,
            "Manifest too large"
        );
        Ok(json!({"inputs":inputs}))
    }
}

impl Selection {
    fn columns(&self, input: &Value) -> Result<Vec<String>> {
        let aliases: Vec<_> = input
            .get("fields")
            .and_then(Value::as_array)
            .context("Missing projection")?
            .iter()
            .filter_map(Value::as_str)
            .map(|key| key.split_once('=').map_or(key, |(alias, _)| alias))
            .collect();
        let Some(fields) = &self.fields else {
            return Ok(aliases.into_iter().map(str::to_owned).collect());
        };
        let mut seen = BTreeSet::new();
        ensure!((1..=32).contains(&fields.len()), "Invalid projection");
        for item in fields {
            let (target, source) =
                item.split_once('=').unwrap_or((item, item));
            ensure!(
                aliases.contains(&source) &&
                    seen.insert(target) &&
                    (1..=63).contains(&target.len()) &&
                    !matches!(
                        target,
                        "__proto__" | "prototype" | "constructor"
                    ) &&
                    target
                        .bytes()
                        .enumerate()
                        .all(|(i, b)| b.is_ascii_alphabetic() ||
                            b == b'_' ||
                            (i > 0 && b.is_ascii_digit())),
                "Invalid model projection"
            );
        }
        Ok(fields.clone())
    }
}
