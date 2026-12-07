//! MCP grants derive their identity and selection from a live generation.

use std::collections::{BTreeMap, HashSet};

use super::*;
use crate::application::usecases::mcp_delegation::{McpAccess, McpReleasePin};
use crate::domain::capabilities::Capability;

pub(super) const REGISTERED_MCP: &str = "registered_mcp";
const MAX_GENERATION_MCP_BINDINGS: usize = 8;
const MAX_GENERATION_MCP_TOOLS: usize = 64;
const MAX_GENERATION_MCP_BYTES: usize = 256 * 1024;

/// Operator-approved MCP metadata assigned to one generation.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RegisteredMcpDescriptor {
    pub(crate) capability_id: String,
    pub(crate) capability_version: String,
    pub(crate) artifact_sha256: String,
    pub(crate) activation_revision: uuid::Uuid,
    pub(crate) workload_alias: String,
    pub(crate) audience: String,
    pub(crate) tools: Vec<RegisteredMcpTool>,
}

/// Approved schemas are advisory to the backend and do not confer access.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RegisteredMcpTool {
    pub(crate) name: String,
    pub(crate) description: String,
    pub(crate) input_schema: serde_json::Map<String, Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) output_schema: Option<serde_json::Map<String, Value>>,
}

/// The deployment-approved authority for one active tenant binding.
pub(crate) struct McpBindingApproval {
    pub(crate) descriptor: RegisteredMcpDescriptor,
    pub(crate) scopes: Vec<String>,
}

impl McpBindingApproval {
    fn permits(
        &self,
        version: &str,
        resource: &str,
        scopes: &[String],
    ) -> bool {
        self.descriptor.capability_version == version &&
            self.descriptor.audience == resource &&
            scopes.iter().all(|scope| self.scopes.contains(scope))
    }
}

/// Selected tools sent to Scribe, with registered bindings kept separate from
/// the legacy identifiers which Scribe resolves itself.
pub(super) struct GenerationMcp {
    pub(super) legacy: Vec<String>,
    pub(super) registered: Vec<RegisteredMcpDescriptor>,
}

/// A legacy exemption is distinct from an absent or revoked registry binding.
pub(crate) enum McpAuthorityDecision {
    Unmanaged,
    Denied,
    Active(McpBindingApproval),
}

/// A deployed MCP version either has Registry authority or an approved
/// legacy exemption; a Registry-only descriptor requires the former.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum McpAvailability {
    Active,
    Unmanaged,
}

pub(crate) type AvailableMcpReleases =
    BTreeMap<(String, String), McpAvailability>;

/// Resolves current tenant authority without trusting a manifest's scope
/// declarations.
#[async_trait::async_trait]
pub(crate) trait McpAuthority: Send + Sync {
    /// Returns exact tenant releases that can be joined to installed tools.
    async fn available(&self, tenant: &str) -> Result<AvailableMcpReleases>;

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
        let available = match &self.mcp_authority {
            Some(authority) => Some(authority.available(actor.tenant).await?),
            None => None,
        };
        Ok(restrict_mcp_catalog(catalog, available.as_ref()))
    }

    /// Resolves operator descriptors only for tools explicitly inherited from
    /// authorized specialist selections. The result is pinned before submit.
    pub(super) async fn generation_mcp(
        &self,
        tenant: &str,
        catalog: &CapabilityCatalog,
        selected: Vec<String>,
        context: Option<&str>,
    ) -> Result<GenerationMcp> {
        let mut tools = GenerationMcp {
            legacy: Vec::new(),
            registered: Vec::new(),
        };
        for id in selected {
            let item = catalog
                .capabilities
                .iter()
                .find(|item| item.id == id)
                .context("Selected tool unavailable")?;
            if item.kind != CapabilityKind::Mcp {
                tools.legacy.push(id);
                continue;
            }

            let Some(authority) = &self.mcp_authority else {
                require_legacy_mcp(item)?;
                tools.legacy.push(id);
                continue;
            };
            let version = item
                .plugin_version
                .as_deref()
                .context("Selected MCP tool version unavailable")?;
            match authority.resolve(tenant, &id, version).await? {
                McpAuthorityDecision::Unmanaged => {
                    require_legacy_mcp(item)?;
                    tools.legacy.push(id);
                },
                McpAuthorityDecision::Denied => {
                    anyhow::bail!("Selected MCP tool inactive")
                },
                McpAuthorityDecision::Active(approved) => {
                    let audience = &approved.descriptor.audience;
                    let scopes = mcp_binding(
                        catalog,
                        std::slice::from_ref(&id),
                        context,
                        &id,
                        audience,
                    )?;
                    ensure!(
                        context.is_none() &&
                            approved.descriptor.capability_id == id &&
                            approved.permits(version, audience, &scopes),
                        "Registered MCP unavailable for generation scope"
                    );
                    ensure!(
                        tools.registered.len() < MAX_GENERATION_MCP_BINDINGS,
                        "Too many registered MCP bindings"
                    );
                    tools.registered.push(approved.descriptor);
                },
            }
        }

        validate_generation_mcp(&tools.registered)?;
        Ok(tools)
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
        let pinned = generation_mcp_pin(&generation.data, capability_id)?;
        let item = catalog
            .capabilities
            .iter()
            .find(|item| item.id == capability_id)
            .context("MCP capability unavailable")?;
        let Some(authority) = &self.mcp_authority else {
            require_legacy_mcp(item)?;
            ensure!(pinned.is_none(), "Registered MCP authority unavailable");
            return Ok(McpAccess::unmanaged(declared_scopes));
        };
        let version = item
            .plugin_version
            .as_deref()
            .context("MCP capability version unavailable")?;
        let decision = authority
            .resolve(actor.tenant, capability_id, version)
            .await?;
        if matches!(decision, McpAuthorityDecision::Unmanaged) {
            require_legacy_mcp(item)?;
        }
        resolve_mcp_authority(
            decision,
            selected.iter().any(|id| id == capability_id),
            version,
            resource,
            declared_scopes,
            pinned.as_ref(),
            branch.as_deref(),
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

fn registry_only_mcp(item: &Capability) -> bool {
    item.kind == CapabilityKind::Mcp &&
        item.parameters_schema
            .pointer("/x-galadril-mcp/binding")
            .and_then(Value::as_str) ==
            Some("registry")
}

fn require_legacy_mcp(item: &Capability) -> Result<()> {
    ensure!(
        !registry_only_mcp(item),
        "Registered MCP requires an active deployment binding"
    );
    Ok(())
}

/// Removes unavailable tools and their dependents from a live view. Persisted
/// specialist selections and their historical outputs keep their original IDs.
fn restrict_mcp_catalog(
    mut catalog: CapabilityCatalog,
    available: Option<&AvailableMcpReleases>,
) -> CapabilityCatalog {
    let mut disabled: HashSet<_> = catalog
        .capabilities
        .iter()
        .filter(|item| item.kind == CapabilityKind::Mcp)
        .filter(|item| {
            let registry_only = registry_only_mcp(item);
            let Some(available) = available else {
                return registry_only;
            };
            let state = item.plugin_version.as_ref().and_then(|version| {
                available.get(&(item.id.clone(), version.clone()))
            });
            match state {
                Some(McpAvailability::Active) => false,
                Some(McpAvailability::Unmanaged) => registry_only,
                None => true,
            }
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

/// Rejects known protected inputs before assigning a remote tool to a
/// generation. Scribe checks argument provenance again before every call.
pub(super) fn admit_registered_mcp_inputs(
    input: &SendInput,
    history: &[Value],
    resume_state: Option<&str>,
    stored_instructions: &str,
) -> Result<()> {
    ensure!(
        !input.agent_ids.is_empty() &&
            input.project_id.is_none() &&
            input.file_ids.is_empty() &&
            input.graph_context.is_none() &&
            input.resume_source.is_none() &&
            history.is_empty() &&
            resume_state.is_none() &&
            stored_instructions.trim().is_empty(),
        "Registered MCP unavailable for this generation's inputs"
    );
    Ok(())
}

fn validate_generation_mcp(
    registered: &[RegisteredMcpDescriptor],
) -> Result<()> {
    ensure!(
        registered.len() <= MAX_GENERATION_MCP_BINDINGS &&
            registered
                .iter()
                .map(|binding| binding.tools.len())
                .sum::<usize>() <=
                MAX_GENERATION_MCP_TOOLS &&
            serde_json::to_vec(registered)?.len() <=
                MAX_GENERATION_MCP_BYTES,
        "Registered MCP generation catalogue exceeds limit"
    );
    Ok(())
}

fn generation_mcp_pin(
    data: &Value,
    capability_id: &str,
) -> Result<Option<RegisteredMcpDescriptor>> {
    let Some(entries) = data.get(REGISTERED_MCP) else {
        return Ok(None);
    };
    let entries = entries.as_array().context("Invalid registered MCP pins")?;
    let mut matching = entries.iter().filter(|entry| {
        entry.get("capability_id").and_then(Value::as_str) ==
            Some(capability_id)
    });
    let selected = matching.next().map(RegisteredMcpDescriptor::deserialize);
    ensure!(matching.next().is_none(), "Ambiguous registered MCP pin");
    Ok(selected.transpose()?)
}

fn resolve_mcp_authority(
    decision: McpAuthorityDecision,
    selected: bool,
    version: &str,
    resource: &str,
    scopes: Vec<String>,
    pinned: Option<&RegisteredMcpDescriptor>,
    context: Option<&str>,
) -> Result<McpAccess> {
    let release = match decision {
        McpAuthorityDecision::Unmanaged => {
            ensure!(pinned.is_none(), "Registered MCP authority unavailable");
            None
        },
        McpAuthorityDecision::Denied => {
            anyhow::bail!("MCP capability inactive")
        },
        McpAuthorityDecision::Active(approved) => {
            ensure!(
                selected &&
                    context.is_none() &&
                    pinned == Some(&approved.descriptor) &&
                    approved.permits(version, resource, &scopes),
                "MCP request exceeds assigned binding"
            );
            Some(McpReleasePin {
                version: approved.descriptor.capability_version,
                artifact_sha256: approved.descriptor.artifact_sha256,
                activation_revision: approved.descriptor.activation_revision,
            })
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
            AvailableMcpReleases::from([(
                ("signalprobe.mcp.find".into(), version.into()),
                McpAvailability::Active,
            )])
        };

        assert_eq!(
            restrict_mcp_catalog(catalog.clone(), Some(&key("7.2.1")))
                .capabilities
                .len(),
            4
        );
        let unavailable = restrict_mcp_catalog(catalog, Some(&key("7.2.2")));
        let remaining: Vec<_> = unavailable
            .capabilities
            .iter()
            .map(|item| item.id.as_str())
            .collect();
        assert_eq!(remaining, ["core.tool.review"]);
        Ok(())
    }

    #[test]
    fn registry_only_mcp_is_hidden_with_unmanaged_classification() -> Result<()>
    {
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
                    "parameters_schema": {
                        "type": "object",
                        "x-galadril-mcp": {"binding": "registry"}
                    }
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
                }]
            }))?)?;
        let key = ("signalprobe.mcp.find".into(), "7.2.1".into());
        let unmanaged = AvailableMcpReleases::from([(
            key.clone(),
            McpAvailability::Unmanaged,
        )]);
        for unavailable in [None, Some(&unmanaged)] {
            assert!(
                restrict_mcp_catalog(catalog.clone(), unavailable)
                    .capabilities
                    .is_empty()
            );
        }
        let active =
            AvailableMcpReleases::from([(key, McpAvailability::Active)]);
        assert_eq!(
            restrict_mcp_catalog(catalog.clone(), Some(&active))
                .capabilities
                .len(),
            2,
        );
        let item = catalog
            .capabilities
            .iter()
            .find(|item| item.kind == CapabilityKind::Mcp)
            .context("Missing MCP fixture")?;
        assert!(require_legacy_mcp(item).is_err());
        let mut legacy = item.clone();
        legacy.parameters_schema = json!({"type": "object"});
        require_legacy_mcp(&legacy)?;
        Ok(())
    }

    fn registered_descriptor() -> RegisteredMcpDescriptor {
        RegisteredMcpDescriptor {
            capability_id: "signalprobe.mcp.find".into(),
            capability_version: "7.2.1".into(),
            artifact_sha256: "a".repeat(64),
            activation_revision: uuid::Uuid::new_v4(),
            workload_alias: "signalprobe-v721".into(),
            audience: "https://mcp.example/signalprobe/mcp".into(),
            tools: Vec::new(),
        }
    }

    fn active(descriptor: RegisteredMcpDescriptor) -> McpAuthorityDecision {
        McpAuthorityDecision::Active(McpBindingApproval {
            descriptor,
            scopes: vec!["signals:read".into()],
        })
    }

    #[test]
    fn generation_mcp_requires_selected_scope_and_exact_audience() -> Result<()>
    {
        let pinned = registered_descriptor();
        let confirm =
            |selected, version: &str, audience: &str, scope: &str, context| {
                resolve_mcp_authority(
                    active(pinned.clone()),
                    selected,
                    version,
                    audience,
                    vec![scope.into()],
                    Some(&pinned),
                    context,
                )
            };
        let approved =
            confirm(true, "7.2.1", &pinned.audience, "signals:read", None)?;
        let expected = McpReleasePin {
            version: pinned.capability_version.clone(),
            artifact_sha256: pinned.artifact_sha256.clone(),
            activation_revision: pinned.activation_revision,
        };
        assert_eq!(approved.release, Some(expected));
        for (selected, version, audience, scope, context) in [
            (
                false,
                "7.2.1",
                pinned.audience.as_str(),
                "signals:read",
                None,
            ),
            (
                true,
                "7.2.2",
                pinned.audience.as_str(),
                "signals:read",
                None,
            ),
            (
                true,
                "7.2.1",
                pinned.audience.as_str(),
                "signals:write",
                None,
            ),
            (
                true,
                "7.2.1",
                "https://foreign.invalid/mcp",
                "signals:read",
                None,
            ),
            (
                true,
                "7.2.1",
                pinned.audience.as_str(),
                "signals:read",
                Some("isolated"),
            ),
        ] {
            assert!(
                confirm(selected, version, audience, scope, context).is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn generation_mcp_rejects_reactivation_before_initial_delegation()
    -> Result<()> {
        let pinned = registered_descriptor();
        let record = json!({"registered_mcp": [&pinned]});
        let pinned = generation_mcp_pin(&record, &pinned.capability_id)?
            .context("Expected generation pin")?;
        let reactivated = RegisteredMcpDescriptor {
            activation_revision: uuid::Uuid::new_v4(),
            ..pinned.clone()
        };
        let changed_artifact = RegisteredMcpDescriptor {
            artifact_sha256: "b".repeat(64),
            ..pinned.clone()
        };
        let moved = RegisteredMcpDescriptor {
            workload_alias: "other-worker".into(),
            ..pinned.clone()
        };
        for decision in [
            active(reactivated),
            active(changed_artifact),
            active(moved),
            McpAuthorityDecision::Denied,
            McpAuthorityDecision::Unmanaged,
        ] {
            assert!(
                resolve_mcp_authority(
                    decision,
                    true,
                    &pinned.capability_version,
                    &pinned.audience,
                    vec!["signals:read".into()],
                    Some(&pinned),
                    None,
                )
                .is_err()
            );
        }
        assert!(
            resolve_mcp_authority(
                active(pinned.clone()),
                true,
                &pinned.capability_version,
                &pinned.audience,
                vec!["signals:read".into()],
                None,
                None,
            )
            .is_err()
        );
        assert_eq!(
            resolve_mcp_authority(
                McpAuthorityDecision::Unmanaged,
                true,
                &pinned.capability_version,
                &pinned.audience,
                vec!["signals:read".into()],
                None,
                None,
            )?
            .release,
            None,
        );
        Ok(())
    }

    #[test]
    fn generation_mcp_input_requires_explicit_agent_and_no_protected_inputs()
    -> Result<()> {
        let request = || {
            SendInput::parse(json!({
                "idempotencyKey": "12345678-1234-1234-1234-123456789abc",
                "prompt": "Count the synthetic observations",
                "modelAlias": "fixture",
                "agentIds": ["a".repeat(32)],
            }))
        };

        let selected = request()?;
        admit_registered_mcp_inputs(&selected, &[], None, "")?;
        assert!(
            admit_registered_mcp_inputs(
                &selected,
                &[json!({"fixture": "history"})],
                None,
                "",
            )
            .is_err()
        );
        assert!(
            admit_registered_mcp_inputs(
                &selected,
                &[],
                Some("checkpoint"),
                ""
            )
            .is_err()
        );

        assert!(
            admit_registered_mcp_inputs(
                &selected,
                &[],
                None,
                "saved instructions"
            )
            .is_err()
        );
        let mut attached = request()?;
        attached.file_ids.push("b".repeat(32));
        assert!(
            admit_registered_mcp_inputs(&attached, &[], None, "").is_err()
        );

        let mut project = request()?;
        project.project_id = Some("c".repeat(32));
        assert!(admit_registered_mcp_inputs(&project, &[], None, "").is_err());

        let mut implicit = request()?;
        implicit.agent_ids.clear();
        assert!(
            admit_registered_mcp_inputs(&implicit, &[], None, "").is_err()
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
