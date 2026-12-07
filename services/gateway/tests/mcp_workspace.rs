//! Workspace tool scopes attenuate existing IAM.

#[path = "../src/domain/mcp_workspace.rs"]
#[expect(dead_code, reason = "Standalone policy tests omit service wiring")]
mod policy;

use anyhow::Result;
use serde_json::json;

#[test]
fn retired_mail_tools_are_denied_by_workspace_and_generation_gates() {
    for operation in ["email", "email_save_draft", "email_send"] {
        let request = json!({"operation": operation, "request": {"operation": "messages"}});
        assert!(policy::required_scope(&request).is_err(), "{operation}");
        for (specialized, library) in
            [(true, true), (true, false), (false, true), (false, false)]
        {
            assert!(!policy::generation_operation_allowed(
                operation,
                specialized,
                library
            ));
        }
    }
}

#[test]
fn workspace_rejects_internal_operations_and_caller_identity() {
    for operation in [
        "mcp_delegate",
        "mcp_authorize",
        "mcp_invoke",
        "agent_state",
        "conversation_memory",
    ] {
        assert!(
            policy::required_scope(&json!({"operation":operation})).is_err()
        );
    }
    assert!(
        serde_json::from_value::<policy::WorkspaceRequest>(
            json!({"tenant":"other", "request":{"operation":"search"}})
        )
        .is_err()
    );
}

#[test]
fn document_read_scope_does_not_grant_mutations() -> Result<()> {
    assert_eq!(
        policy::required_scope(
            &json!({"operation":"document_templates","request":{"action":"list"}})
        )?,
        "documents:read"
    );
    assert_eq!(
        policy::required_scope(
            &json!({"operation":"document_templates","request":{"action":"put"}})
        )?,
        "documents:write"
    );
    assert_eq!(
        policy::required_scope(&json!({"operation":"compile_document"}))?,
        "documents:write"
    );
    assert!(policy::required_scope(&json!({"operation":"document_templates","request":{"action":"enable_plugin"}})).is_err());
    Ok(())
}

#[test]
fn execution_scope_is_stable_but_separates_users_tenants_clients_and_projects()
{
    let scope = policy::execution_id("tenant", "user", "client", None);
    assert_eq!(
        scope,
        policy::execution_id("tenant", "user", "client", None)
    );
    for other in [
        policy::execution_id("other", "user", "client", None),
        policy::execution_id("tenant", "other", "client", None),
        policy::execution_id("tenant", "user", "other", None),
        policy::execution_id("tenant", "user", "client", Some("project")),
    ] {
        assert_ne!(scope, other);
    }
}

#[test]
fn native_mcp_limits_retrieval_but_retains_document_and_web_tools() {
    assert!(policy::generation_operation_allowed(
        "compile_document",
        true,
        true
    ));
    assert!(!policy::generation_operation_allowed("search", true, true));
    assert!(!policy::generation_operation_allowed(
        "document_templates",
        false,
        false
    ));
    assert!(policy::generation_operation_allowed("web", false, false));
    for operation in [
        "mcp_delegate",
        "mcp_authorize",
        "agent_state",
        "conversation_memory",
        "unknown",
    ] {
        assert!(!policy::generation_operation_allowed(
            operation, false, true
        ));
    }
}
