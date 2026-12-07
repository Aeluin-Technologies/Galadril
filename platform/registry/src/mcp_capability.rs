//! Operator-approved contract for one executable MCP namespace.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

const MAX_TOOLS: usize = 64;
const MAX_SCOPES: usize = 32;
const MAX_TOOL_SCHEMA_BYTES: usize = 16 * 1024;
const MAX_TOOL_CATALOGUE_BYTES: usize = 256 * 1024;

/// The deployment controls artifact, workload identity and OAuth audience.
/// A published tool does not acquire authority to choose its own destination.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct McpToolBinding {
    artifact_sha256: String,
    workload_alias: String,
    audience: String,
    scopes: Vec<String>,
    tools: Vec<McpToolContract>,
}

/// Metadata and schemas approved for a named tool on the isolated workload.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct McpToolContract {
    name: String,
    description: String,
    input_schema: Map<String, Value>,
    output_schema: Option<Map<String, Value>>,
}

impl McpToolBinding {
    /// Rejects ambiguous scopes, malformed identities and unbounded schemas.
    pub(crate) fn validate(&self) -> Result<()> {
        ensure!(
            self.artifact_sha256.len() == 64 &&
                self.artifact_sha256.bytes().all(|byte| {
                    byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
                }),
            "Invalid MCP artifact digest"
        );
        ensure!(
            self.workload_alias.len() <= 64 &&
                self.workload_alias
                    .as_bytes()
                    .first()
                    .is_some_and(u8::is_ascii_lowercase) &&
                self.workload_alias.bytes().all(|byte| {
                    byte.is_ascii_lowercase() ||
                        byte.is_ascii_digit() ||
                        byte == b'-'
                }),
            "Invalid MCP workload alias"
        );
        let audience = reqwest::Url::parse(&self.audience)
            .context("Invalid MCP audience")?;
        ensure!(
            audience.as_str() == self.audience &&
                self.audience.len() <= 2048 &&
                audience.scheme() == "https" &&
                audience.host_str().is_some() &&
                audience.username().is_empty() &&
                audience.password().is_none() &&
                audience.query().is_none() &&
                audience.fragment().is_none() &&
                audience.port() != Some(0),
            "Invalid MCP audience"
        );
        let mut scopes = BTreeSet::new();
        ensure!(
            (1..=MAX_SCOPES).contains(&self.scopes.len()) &&
                self.scopes.iter().all(|scope| {
                    !scope.is_empty() &&
                        scope.len() <= 128 &&
                        scope.bytes().all(|byte| byte.is_ascii_graphic()) &&
                        scopes.insert(scope)
                }),
            "Invalid MCP scopes"
        );
        ensure!(
            (1..=MAX_TOOLS).contains(&self.tools.len()),
            "Invalid MCP tool catalogue size"
        );
        let mut names = BTreeSet::new();
        let mut bytes = 0;
        for tool in &self.tools {
            ensure!(names.insert(&tool.name), "Repeated MCP tool identifier");
            bytes += tool.validate()?;
            ensure!(
                bytes <= MAX_TOOL_CATALOGUE_BYTES,
                "MCP tool catalogue exceeds limit"
            );
        }
        Ok(())
    }

    pub(crate) fn artifact_sha256(&self) -> &str {
        &self.artifact_sha256
    }

    pub(crate) fn workload_alias(&self) -> &str {
        &self.workload_alias
    }

    pub(crate) fn audience(&self) -> &str {
        &self.audience
    }

    pub(crate) fn scopes(&self) -> &[String] {
        &self.scopes
    }

    pub(crate) fn tools(&self) -> &[McpToolContract] {
        &self.tools
    }
}

impl McpToolContract {
    fn validate(&self) -> Result<usize> {
        ensure!(
            (1..=128).contains(&self.name.len()) &&
                self.name.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() ||
                        matches!(byte, b'.' | b'-' | b'_')
                }) &&
                (1..=4096).contains(&self.description.len()) &&
                self.input_schema.get("type").and_then(Value::as_str) ==
                    Some("object"),
            "Invalid MCP tool contract"
        );
        let input = self.input_schema_json()?.len();
        let output = self.output_schema_json()?.map_or(0, |bytes| bytes.len());
        ensure!(
            input <= MAX_TOOL_SCHEMA_BYTES && output <= MAX_TOOL_SCHEMA_BYTES,
            "MCP tool schema exceeds limit"
        );
        Ok(self.name.len() + self.description.len() + input + output)
    }

    pub(crate) fn name(&self) -> &str {
        &self.name
    }

    pub(crate) fn description(&self) -> &str {
        &self.description
    }

    pub(crate) fn input_schema_json(&self) -> Result<Vec<u8>> {
        serde_json::to_vec(&self.input_schema)
            .context("Invalid MCP input schema")
    }

    pub(crate) fn output_schema_json(&self) -> Result<Option<Vec<u8>>> {
        self.output_schema
            .as_ref()
            .map(serde_json::to_vec)
            .transpose()
            .context("Invalid MCP output schema")
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn approved_fixture() -> Value {
        json!({
            "artifact_sha256": "a".repeat(64),
            "workload_alias": "fixture-worker",
            "audience": "https://mcp.example/fixture/mcp",
            "scopes": ["signals:read"],
            "tools": [{
                "name": "count_signals",
                "description": "Count signals in the observation.",
                "input_schema": { "type": "object", "additionalProperties": false },
                "output_schema": { "type": "object" },
            }],
        })
    }

    #[test]
    fn validates_exact_workload_and_tool_contract() -> Result<()> {
        let approval: McpToolBinding =
            serde_json::from_value(approved_fixture())?;
        approval.validate()?;
        assert_eq!(approval.workload_alias(), "fixture-worker");
        assert_eq!(approval.artifact_sha256(), "a".repeat(64));
        assert_eq!(approval.audience(), "https://mcp.example/fixture/mcp");
        assert_eq!(approval.scopes(), ["signals:read"]);
        let [tool] = approval.tools() else {
            anyhow::bail!("Missing fixture tool");
        };
        assert_eq!(tool.name(), "count_signals");
        assert_eq!(tool.description(), "Count signals in the observation.");
        assert_eq!(
            serde_json::from_slice::<Value>(&tool.input_schema_json()?)?,
            json!({"type":"object","additionalProperties":false})
        );
        Ok(())
    }

    #[test]
    fn rejects_scope_and_transport_changes() -> Result<()> {
        for (field, invalid) in [
            ("audience", json!("https://name@fixture.invalid/mcp")),
            ("audience", json!("http://fixture.invalid/mcp")),
            (
                "audience",
                json!("https://fixture.invalid/mcp?other=namespace"),
            ),
            ("workload_alias", json!("https://fixture.invalid/mcp")),
            ("artifact_sha256", json!("A".repeat(64))),
            ("scopes", json!(["signals:read", "signals:read"])),
            ("scopes", json!(["signals:read signals:write"])),
        ] {
            let mut document = approved_fixture();
            document[field] = invalid;
            let approval: McpToolBinding = serde_json::from_value(document)?;
            assert!(approval.validate().is_err(), "Accepted {field}");
        }
        let mut document = approved_fixture();
        document["endpoint"] = json!("https://fixture.invalid/mcp");
        assert!(serde_json::from_value::<McpToolBinding>(document).is_err());
        Ok(())
    }
}
