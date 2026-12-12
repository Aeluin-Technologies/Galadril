//! OAuth scopes restrict operations before live tenant and resource IAM
//! checks.

use anyhow::{Context, Result, bail};
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const CAPABILITY: &str = "core.mcp.workspace";

pub fn resource() -> String {
    std::env::var("MCP_WORKSPACE_RESOURCE")
        .unwrap_or_else(|_| "https://mcp.gravitalia.com/workspace/mcp".into())
}

/// Native mediation cannot broaden the tool selection of confidential
/// conversations.
pub fn generation_operation_allowed(
    operation: &str,
    specialized: bool,
    library: bool,
) -> bool {
    match operation {
        "document_templates" | "compile_document" | "document_job" |
        "redact_document" | "read_file" | "document_search" => {
            library || specialized
        },
        "web" => true,
        "search" | "evidence" | "graph" | "causal" | "context" => !specialized,
        _ => false,
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkspaceRequest {
    pub project_id: Option<String>,
    pub request: Value,
}

/// Exact operation allowlists limit the workspace tool surface.
pub fn required_scope(request: &Value) -> Result<&'static str> {
    match request.get("operation").and_then(Value::as_str) {
        Some(
            "search" | "graph" | "causal" | "evidence" | "plugin_references",
        ) => Ok("data:read"),
        Some("document_templates") => match request
            .pointer("/request/action")
            .and_then(Value::as_str)
            .context("Missing template action")?
        {
            "list" | "read" | "plugin_catalog" => Ok("documents:read"),
            "put" | "publish" | "delete" | "export" | "document_case" => {
                Ok("documents:write")
            },
            _ => bail!("MCP template operation denied"),
        },
        Some("request_document_signature") => Ok("documents:read"),
        Some("compile_document" | "document_job") => Ok("documents:write"),
        _ => bail!("MCP operation denied"),
    }
}

/// Stable, length-delimited identities let jobs survive MCP reconnects without
/// crossing principals.
pub fn execution_id(
    tenant: &str,
    user: &str,
    client: &str,
    project: Option<&str>,
) -> String {
    let mut hash = Sha256::new();
    for field in [
        "mcp-workspace-v1",
        tenant,
        user,
        client,
        project.unwrap_or(""),
    ] {
        hash.update((field.len() as u64).to_be_bytes());
        hash.update(field.as_bytes());
    }
    format!("{:x}", hash.finalize())
}
