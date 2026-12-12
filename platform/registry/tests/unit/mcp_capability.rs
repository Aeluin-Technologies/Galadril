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
    let approval: McpToolBinding = serde_json::from_value(approved_fixture())?;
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
        document
            .as_object_mut()
            .context("Fixture MCP binding missing")?
            .insert(field.into(), invalid);
        let approval: McpToolBinding = serde_json::from_value(document)?;
        assert!(approval.validate().is_err(), "Accepted {field}");
    }
    let mut document = approved_fixture();
    document
        .as_object_mut()
        .context("Fixture MCP binding missing")?
        .insert("endpoint".into(), json!("https://fixture.invalid/mcp"));
    assert!(serde_json::from_value::<McpToolBinding>(document).is_err());
    Ok(())
}
