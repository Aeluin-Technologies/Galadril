//! Typed projections for the trusted Vision host.
//!
//! The Registry derives one commitment from four ordered endpoint types and
//! the canonical schema and any approved parent output key. The schema
//! stays private to the hosts.
//! Host approval is supplied independently and never goes to an executable.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use galadril_ontology::composition::Plan;
use galadril_ontology::shapes::Schema;
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

fn field_name(name: &str) -> bool {
    name.len() <= 64 &&
        name.as_bytes().first().is_some_and(u8::is_ascii_alphabetic) &&
        name.bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}

/// Checks only the closed wire grammar of an algorithm approval. Version
/// two adds one exact result key. It still requires a Registry-approved
/// composition, matching published producer and live authorization at use.
#[must_use]
pub fn valid_algorithm_projection(
    version: u32,
    input_path: &str,
    output_key: &str,
) -> bool {
    if !matches!(version, 1 | 2) ||
        !field_name(output_key) ||
        input_path.split('.').take(9).count() > 8
    {
        return false;
    }
    let mut path = input_path.split('.');
    match path.next() {
        Some("data") => path.all(field_name),
        Some("record") => {
            path.next() == Some("raw_payload") &&
                path.next().is_some_and(field_name) &&
                path.all(field_name)
        },
        Some("algorithm_results") if version == 2 => {
            path.next()
                .is_some_and(|key| field_name(key) && key != output_key) &&
                path.next().is_none()
        },
        _ => false,
    }
}

/// Private operator deployment data for one plugin projection. The schema
/// is the complete body of the corresponding native GOL types block.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProjectionApproval {
    schema: String,
    input_port: String,
    read: String,
    write: String,
    output_port: String,
    #[serde(default, deserialize_with = "parent_key")]
    parent_output: Option<String>,
}

fn parent_key<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<String>, D::Error> {
    let key = String::deserialize(deserializer)?;
    if !field_name(&key) {
        return Err(serde::de::Error::custom("invalid result key"));
    }
    Ok(Some(key))
}

/// A statically checked value profile. No permission is conveyed by a match.
/// Call only after admission to the exact publication and authorized route.
pub struct ProjectionContract {
    schema: Schema,
    input: [String; 2],
    output: [String; 2],
    pin: String,
    parent_output: Option<String>,
}

impl ProjectionApproval {
    /// Compiles private deployment input. Returns nothing on any failure to
    /// avoid disclosing type names, declarations or constraints.
    #[must_use]
    pub fn compile(self) -> Option<ProjectionContract> {
        let schema = Schema::compile(&self.schema).ok()?;
        let digest = Sha256::digest(schema.canonical_bytes().ok()?).into();
        let endpoints =
            [&self.input_port, &self.read, &self.write, &self.output_port];
        for name in endpoints {
            schema.requirements(name).ok()?;
        }
        let pin = commitment(
            digest,
            endpoints.map(String::as_str),
            self.parent_output.as_deref(),
        );
        Some(ProjectionContract {
            schema,
            input: [self.input_port, self.read],
            output: [self.write, self.output_port],
            pin,
            parent_output: self.parent_output,
        })
    }
}

impl ProjectionContract {
    /// Opaque commitment to match against the permit-covered definition.
    #[must_use]
    pub fn pin(&self) -> &str {
        &self.pin
    }

    /// Sole key readable from a checkpointed predecessor. An absent key
    /// confines this contract to external input projections.
    #[must_use]
    pub fn parent_output(&self) -> Option<&str> {
        self.parent_output.as_deref()
    }

    /// Check the exact projected input against its port and read contract.
    #[must_use]
    pub fn accepts_input(&self, value: &Value) -> bool {
        self.accepts(value, &self.input)
    }

    /// Check an untrusted proposal against its write contract and destination.
    #[must_use]
    pub fn accepts_output(&self, value: &Value) -> bool {
        self.accepts(value, &self.output)
    }

    fn accepts(&self, value: &Value, names: &[String; 2]) -> bool {
        let encoded = if value.is_object() || value.is_array() {
            let mut canonical = value.clone();
            canonical.sort_all_objects();
            serde_json::to_vec(&canonical)
        } else {
            serde_json::to_vec(value)
        };
        let Ok(bytes) = encoded else {
            return false;
        };
        let [first, second] = names;
        self.schema.validate(first, &bytes).is_ok() &&
            (first == second ||
                self.schema.validate(second, &bytes).is_ok())
    }
}

fn commitment(
    schema: [u8; 32],
    endpoints: [&str; 4],
    parent: Option<&str>,
) -> String {
    let mut digest = Sha256::new();
    digest.update(b"galadril.gol.projection.v2\0");
    digest.update(schema);
    // GOL identifiers never contain NUL. Keep the four positions distinct.
    for name in endpoints {
        digest.update(name.as_bytes());
        digest.update([0]);
    }
    if let Some(key) = parent {
        digest.update(b"parent_output\0");
        digest.update(key.as_bytes());
        digest.update([0]);
    }
    format!("{:x}", digest.finalize())
}

/// Seal only a graph already reconciled with every active installation.
/// Existing external projection approvals retain their original pin.
pub(crate) fn seal(plan: &Plan, definition: &mut Value) -> Result<()> {
    let schema = plan
        .schema_digest()
        .context("Missing approved type schema")?;
    let mut pins = BTreeMap::new();
    for step in plan.actions().values() {
        let (source, read) = step
            .reads
            .first_key_value()
            .context("Missing input projection")?;
        let (target, write) = step
            .writes
            .first_key_value()
            .context("Missing output projection")?;
        let input = plan.ports().get(source).context("Missing input port")?;
        let output =
            plan.ports().get(target).context("Missing output port")?;
        let pin = commitment(
            schema,
            [
                input.shape.as_str(),
                read.as_str(),
                write.as_str(),
                output.shape.as_str(),
            ],
            source.as_str().strip_prefix("algorithm_results."),
        );
        ensure!(
            pins.insert(step.capability.as_str(), pin).is_none(),
            "Ambiguous projection"
        );
    }
    for step in definition
        .get_mut("pipeline")
        .and_then(Value::as_array_mut)
        .context("Missing active graph")?
    {
        let id = step
            .get("capability_id")
            .and_then(Value::as_str)
            .context("Missing capability")?;
        let pin = pins.remove(id).context("Missing approved projection")?;
        let binding = step
            .get_mut("capability_binding")
            .and_then(Value::as_object_mut)
            .context("Missing approved binding")?;
        ensure!(
            matches!(
                binding.get("projection_version").and_then(Value::as_u64),
                Some(1 | 2)
            ) && !binding.contains_key("gol_projection_sha256"),
            "Unexpected stored projection"
        );
        binding.insert("projection_version".into(), Value::from(2));
        binding.insert("gol_projection_sha256".into(), Value::String(pin));
    }
    Ok(())
}
