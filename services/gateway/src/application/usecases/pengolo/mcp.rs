//! MCP grants derive their identity and selection from a live generation.

use std::collections::{BTreeSet, HashSet};

use super::*;
use crate::application::usecases::mcp_delegation::{McpAccess, McpReleasePin};

/// The deployment-approved authority for one active tenant binding.
pub(crate) struct McpBindingApproval {
    pub(crate) release: McpReleasePin,
    pub(crate) audience: String,
    pub(crate) scopes: Vec<String>,
}

/// A legacy exemption is distinct from an absent or revoked registry binding.
pub(crate) enum McpAuthorityDecision {
    Unmanaged,
    Denied,
    Active(McpBindingApproval),
}

/// Resolves current tenant authority without trusting a manifest's scope
/// declarations.
#[async_trait::async_trait]
pub(crate) trait McpAuthority: Send + Sync {
    /// Returns exact tenant releases that can be joined to installed tools.
    async fn available(
        &self,
        tenant: &str,
    ) -> Result<BTreeSet<(String, String)>>;

    async fn resolve(
        &self,
        tenant: &str,
        capability_id: &str,
        version: &str,
    ) -> Result<McpAuthorityDecision>;
}

impl PengoloService {
    /// Joins discoverable runtime tools to live tenant authority.
    pub(super) async fn active_mcp_catalog(
        &self,
        actor: &Principal<'_>,
    ) -> Result<CapabilityCatalog> {
        let catalog = self.agent.capabilities().await?;
        let Some(authority) = &self.mcp_authority else {
            return Ok(catalog);
        };
        let available = authority.available(actor.tenant).await?;
        Ok(restrict_mcp_catalog(catalog, &available))
    }

    #[tracing::instrument(skip_all)]
    pub(crate) async fn authorize_mcp(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        temporary: bool,
        capability_id: &str,
        resource: &str,
    ) -> Result<McpAccess> {
        let chat = self
            .authorize_generation(actor, generation, temporary)
            .await?;
        ensure!(
            generation.owner_id == actor.user &&
                matches!(
                    generation.data.get("status").and_then(Value::as_str),
                    Some("pending" | "running")
                ),
            "MCP generation is no longer active"
        );
        if capability_id == crate::domain::mcp_workspace::CAPABILITY {
            ensure!(
                resource == crate::domain::mcp_workspace::resource(),
                "MCP resource mismatch"
            );
            return Ok(McpAccess::unmanaged(vec!["workspace:use".into()]));
        }
        let input: SendInput = parse(
            generation
                .data
                .get("input")
                .cloned()
                .context("Missing MCP generation input")?,
        )?;
        let project = if let Some(id) = &generation.project_id {
            Some(self.project(actor, id).await?)
        } else {
            None
        };
        let branch = execution_context(project.as_ref().unwrap_or(&chat))?;
        let catalog = self.agent.capabilities().await?;
        let branch = registered_context(&catalog, branch.as_deref())?;
        let (_, selected, _) = self
            .selected_agents(actor, &input, branch.as_deref(), &catalog)
            .await?;
        let declared_scopes = mcp_binding(
            &catalog,
            &selected,
            branch.as_deref(),
            capability_id,
            resource,
        )?;
        let Some(authority) = &self.mcp_authority else {
            return Ok(McpAccess::unmanaged(declared_scopes));
        };
        let version = catalog
            .capabilities
            .iter()
            .find(|item| item.id == capability_id)
            .and_then(|item| item.plugin_version.as_deref())
            .context("MCP capability version unavailable")?;
        let decision = authority
            .resolve(actor.tenant, capability_id, version)
            .await?;
        resolve_mcp_authority(
            decision,
            selected.iter().any(|id| id == capability_id),
            version,
            resource,
            declared_scopes,
        )
    }

    pub(crate) async fn authorize_workspace_operation(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        temporary: bool,
        operation: &str,
    ) -> Result<()> {
        let chat = self
            .authorize_generation(actor, generation, temporary)
            .await?;
        let input: SendInput = parse(
            generation
                .data
                .get("input")
                .cloned()
                .context("Missing generation input")?,
        )?;
        let project = match generation.project_id.as_deref() {
            Some(id) => Some(self.project(actor, id).await?),
            None => None,
        };
        let specialized =
            execution_context(project.as_ref().unwrap_or(&chat))?.is_some();
        ensure!(
            crate::domain::mcp_workspace::generation_operation_allowed(
                operation,
                specialized,
                !input.temporary || input.with_library
            ),
            "MCP operation outside generation scope"
        );
        Ok(())
    }
}

/// Removes unavailable tools and their dependents from a live view. Persisted
/// specialist selections and their historical outputs keep their original IDs.
fn restrict_mcp_catalog(
    mut catalog: CapabilityCatalog,
    available: &BTreeSet<(String, String)>,
) -> CapabilityCatalog {
    let mut disabled: HashSet<_> = catalog
        .capabilities
        .iter()
        .filter(|item| item.kind == CapabilityKind::Mcp)
        .filter(|item| {
            item.plugin_version.as_ref().is_none_or(|version| {
                !available.contains(&(item.id.clone(), version.clone()))
            })
        })
        .map(|item| item.id.clone())
        .collect();
    loop {
        let dependents: Vec<_> = catalog
            .capabilities
            .iter()
            .filter(|item| !disabled.contains(&item.id))
            .filter(|item| {
                item.compatibility
                    .requires
                    .iter()
                    .any(|id| disabled.contains(id))
            })
            .map(|item| item.id.clone())
            .collect();
        if dependents.is_empty() {
            break;
        }
        disabled.extend(dependents);
    }
    catalog
        .capabilities
        .retain(|item| !disabled.contains(&item.id));
    catalog
}

fn resolve_mcp_authority(
    decision: McpAuthorityDecision,
    selected: bool,
    version: &str,
    resource: &str,
    scopes: Vec<String>,
) -> Result<McpAccess> {
    let release = match decision {
        McpAuthorityDecision::Unmanaged => None,
        McpAuthorityDecision::Denied => {
            anyhow::bail!("MCP capability inactive")
        },
        McpAuthorityDecision::Active(approved) => {
            ensure!(
                selected &&
                    approved.release.version == version &&
                    approved.audience == resource &&
                    scopes
                        .iter()
                        .all(|scope| approved.scopes.contains(scope)),
                "MCP request exceeds approved binding"
            );
            Some(approved.release)
        },
    };
    Ok(McpAccess { scopes, release })
}

/// Private contexts accept only MCP bindings that can be attenuated at
/// execution.
pub(super) fn mediated_tools(
    catalog: &CapabilityCatalog,
    selected: &[String],
    context: Option<&str>,
) -> bool {
    selected.iter().all(|id| {
        let Some(capability) =
            catalog.capabilities.iter().find(|item| &item.id == id)
        else {
            return false;
        };
        if capability.kind != CapabilityKind::Mcp {
            return true;
        }
        capability
            .parameters_schema
            .pointer("/x-galadril-mcp/resource")
            .and_then(Value::as_str)
            .is_some_and(|resource| {
                mcp_binding(catalog, selected, context, id, resource).is_ok()
            })
    })
}

/// Derives authority from installed metadata after live generation checks.
fn mcp_binding(
    catalog: &CapabilityCatalog,
    selected: &[String],
    context: Option<&str>,
    capability_id: &str,
    resource: &str,
) -> Result<Vec<String>> {
    let capability = catalog
        .capabilities
        .iter()
        .find(|item| item.id == capability_id)
        .context("MCP unavailable")?;
    ensure!(
        capability.default_mcp() ||
            selected.iter().any(|id| id == capability_id),
        "MCP was not selected for this generation"
    );
    ensure!(
        capability.kind == CapabilityKind::Mcp,
        "MCP scope unavailable"
    );
    ensure!(
        capability.execution ==
            crate::domain::capabilities::CapabilityExecution::Registered &&
            capability.plugin_id.is_some(),
        "MCP execution unavailable"
    );
    ensure!(
        catalog.execution_allowed(capability_id, context),
        "MCP context unavailable"
    );
    let binding = capability
        .parameters_schema
        .get("x-galadril-mcp")
        .context("MCP binding unavailable")?;
    ensure!(
        binding.get("resource").and_then(Value::as_str) == Some(resource),
        "MCP resource mismatch"
    );
    let scopes: Vec<String> = serde_json::from_value(
        binding
            .get("scopes")
            .cloned()
            .context("MCP scopes unavailable")?,
    )?;
    ensure!(
        !scopes.is_empty() &&
            scopes.len() <= 32 &&
            scopes
                .iter()
                .all(|scope| !scope.is_empty() && scope.len() <= 128),
        "Invalid MCP scopes"
    );
    Ok(scopes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unavailable_exact_mcp_releases_and_dependents_leave_discovery()
    -> Result<()> {
        let catalog =
            CapabilityCatalog::parse(&serde_json::to_vec(&json!({
                "schema_version": 1,
                "capabilities": [{
                    "id": "signalprobe.mcp.find",
                    "plugin_id": "signalprobe",
                    "plugin_version": "7.2.1",
                    "kind": "mcp",
                    "targets": ["scribe"],
                    "name": "Find signals",
                    "description": "Count signals",
                    "parameters_schema": {"type": "object"}
                }, {
                    "id": "signalprobe.skill.find",
                    "plugin_id": "signalprobe",
                    "plugin_version": "7.2.1",
                    "kind": "skill",
                    "targets": ["scribe"],
                    "name": "Find signals",
                    "description": "Count signals",
                    "parameters_schema": {"type": "object"},
                    "compatibility": {"requires": ["signalprobe.mcp.find"]}
                }, {
                    "id": "signalprobe.skill.review",
                    "plugin_id": "signalprobe",
                    "plugin_version": "7.2.1",
                    "kind": "skill",
                    "targets": ["scribe"],
                    "name": "Review signals",
                    "description": "Review signals",
                    "parameters_schema": {"type": "object"},
                    "compatibility": {"requires": ["signalprobe.skill.find"]}
                }, {
                    "id": "core.tool.review",
                    "plugin_id": "core",
                    "plugin_version": "1.0.0",
                    "kind": "algorithm",
                    "targets": ["scribe"],
                    "name": "Core review",
                    "description": "Review evidence",
                    "parameters_schema": {"type": "object"}
                }]
            }))?)?;
        let key = |version: &str| {
            BTreeSet::from([("signalprobe.mcp.find".into(), version.into())])
        };

        assert_eq!(
            restrict_mcp_catalog(catalog.clone(), &key("7.2.1"))
                .capabilities
                .len(),
            4
        );
        let unavailable = restrict_mcp_catalog(catalog, &key("7.2.2"));
        let remaining: Vec<_> = unavailable
            .capabilities
            .iter()
            .map(|item| item.id.as_str())
            .collect();
        assert_eq!(remaining, ["core.tool.review"]);
        Ok(())
    }

    #[test]
    fn dynamic_approval_limits_scope_and_pins_exact_release() -> Result<()> {
        let pin = McpReleasePin {
            version: "7.2.1".into(),
            artifact_sha256: "a".repeat(64),
            activation_revision: uuid::Uuid::new_v4(),
        };
        let audience = "https://mcp.example/signalprobe/mcp";
        let approved = || {
            McpAuthorityDecision::Active(McpBindingApproval {
                release: pin.clone(),
                audience: audience.into(),
                scopes: vec!["signals:read".into()],
            })
        };
        let confirm = |decision, selected, version, resource, scope: &str| {
            resolve_mcp_authority(
                decision,
                selected,
                version,
                resource,
                vec![scope.into()],
            )
        };
        let access =
            confirm(approved(), true, "7.2.1", audience, "signals:read")?;
        assert_eq!(access.release, Some(pin.clone()));
        assert!(
            confirm(approved(), true, "7.2.2", audience, "signals:read")
                .is_err()
        );
        assert!(
            confirm(approved(), true, "7.2.1", audience, "signals:write")
                .is_err()
        );
        assert!(
            confirm(
                approved(),
                true,
                "7.2.1",
                "https://foreign.invalid/mcp",
                "signals:read"
            )
            .is_err()
        );
        assert!(
            confirm(approved(), false, "7.2.1", audience, "signals:read")
                .is_err()
        );
        assert!(
            confirm(
                McpAuthorityDecision::Denied,
                true,
                "7.2.1",
                audience,
                "signals:read"
            )
            .is_err()
        );
        assert_eq!(
            confirm(
                McpAuthorityDecision::Unmanaged,
                true,
                "7.2.1",
                audience,
                "signals:read"
            )?
            .release,
            None
        );
        Ok(())
    }

    #[test]
    fn selection_context_and_resource_all_constrain_mcp_authority()
    -> Result<()> {
        let catalog = CapabilityCatalog::parse(&serde_json::to_vec(
            &json!({
                "schema_version": 1,
                "capabilities": [{
                    "id": "fixture.mcp.research", "plugin_id": "fixture", "plugin_version": "1.0.0",
                    "execution": "registered", "kind": "mcp", "targets": ["scribe"],
                    "name": "Fixture", "description": "Public research",
                    "parameters_schema": {"type": "object", "x-galadril-mcp": {
                        "resource": "https://mcp.example/research/mcp", "scopes": ["research:read"]
                    }},
                    "execution_profile": {"requires_context": "fixture.context", "contexts": [
                        {"id": "fixture.context", "name": "Fixture"}
                    ]}
                }]
            }),
        )?)?;
        let selected = vec!["fixture.mcp.research".to_owned()];
        assert!(mediated_tools(&catalog, &selected, Some("fixture.context")));
        assert!(!mediated_tools(&catalog, &selected, Some("fixture.other")));
        assert!(mediated_tools(&catalog, &[], Some("fixture.context")));
        assert!(!mediated_tools(
            &catalog,
            &["unknown".to_owned()],
            Some("fixture.context")
        ));
        let mut direct = catalog.clone();
        direct
            .capabilities
            .first_mut()
            .context("Missing fixture capability")?
            .parameters_schema = json!({"type":"object"});
        assert!(!mediated_tools(&direct, &selected, Some("fixture.context")));
        let mut declared = catalog.clone();
        declared
            .capabilities
            .first_mut()
            .context("Missing fixture capability")?
            .execution =
            crate::domain::capabilities::CapabilityExecution::Declared;
        assert!(!mediated_tools(
            &declared,
            &selected,
            Some("fixture.context")
        ));

        assert_eq!(
            mcp_binding(
                &catalog,
                &selected,
                Some("fixture.context"),
                "fixture.mcp.research",
                "https://mcp.example/research/mcp"
            )?,
            vec!["research:read"]
        );
        assert!(
            mcp_binding(
                &catalog,
                &[],
                Some("fixture.context"),
                "fixture.mcp.research",
                "https://mcp.example/research/mcp"
            )
            .is_err()
        );
        assert!(
            mcp_binding(
                &catalog,
                &selected,
                Some("fixture.other"),
                "fixture.mcp.research",
                "https://mcp.example/research/mcp"
            )
            .is_err()
        );
        assert!(
            mcp_binding(
                &catalog,
                &selected,
                Some("fixture.context"),
                "fixture.mcp.research",
                "https://foreign.example/research/mcp"
            )
            .is_err()
        );
        let mut shared = catalog.clone();
        let capability = shared
            .capabilities
            .first_mut()
            .context("Missing fixture capability")?;
        capability.execution_profile.requires_context = None;
        capability
            .parameters_schema
            .get_mut("x-galadril-mcp")
            .and_then(serde_json::Value::as_object_mut)
            .context("Missing fixture MCP metadata")?
            .insert("available_by_default".into(), json!(true));
        for context in [None, Some("fixture.context")] {
            assert_eq!(
                mcp_binding(
                    &shared,
                    &[],
                    context,
                    "fixture.mcp.research",
                    "https://mcp.example/research/mcp",
                )?,
                vec!["research:read"]
            );
        }
        Ok(())
    }
}
