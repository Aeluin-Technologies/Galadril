//! Resolves executable MCP authority over the authenticated Registry channel.

use std::collections::BTreeSet;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto;
use tokio::time::{Instant, timeout, timeout_at};

use crate::application::ports::capability_activation::parse_activation_revision;
use crate::application::usecases::pengolo::{
    AvailableMcpReleases, McpAuthority, McpAuthorityDecision, McpAvailability,
    McpBindingApproval, RegisteredMcpDescriptor, RegisteredMcpTool,
};

const AUTHORITY_TIMEOUT: Duration = Duration::from_secs(10);

pub(crate) struct RegistryMcpAuthority(RegistryClient);

impl RegistryMcpAuthority {
    pub(crate) fn new(client: RegistryClient) -> Self {
        Self(client)
    }
}

#[async_trait::async_trait]
impl McpAuthority for RegistryMcpAuthority {
    async fn available(&self, tenant: &str) -> Result<AvailableMcpReleases> {
        let mut client = self.0.clone();
        let mut available = AvailableMcpReleases::new();
        let mut token: Option<String> = None;
        let deadline = Instant::now() + AUTHORITY_TIMEOUT;
        for _ in 0..40 {
            let page = timeout_at(
                deadline,
                client.list_executable_capabilities(
                    proto::ListExecutableCapabilitiesRequest {
                        tenant_id: tenant.into(),
                        limit: 10,
                        page_token: token.clone(),
                    },
                ),
            )
            .await
            .context("MCP capability discovery deadline exceeded")?
            .context("MCP capability authority unavailable")?
            .into_inner();
            ensure!(
                page.capabilities.len() <= 10,
                "Invalid MCP capability catalogue page"
            );
            for response in page.capabilities {
                if let Some((key, availability)) = available_release(response)?
                {
                    ensure!(
                        available.insert(key, availability).is_none(),
                        "Duplicate MCP capability resolution"
                    );
                }
            }
            if page.next_page_token.is_none() {
                return Ok(available);
            }
            ensure!(
                page.next_page_token.as_ref().is_some_and(|next| {
                    !next.is_empty() &&
                        token.as_ref().is_none_or(|old| next != old)
                }),
                "Invalid MCP capability catalogue continuation"
            );
            token = page.next_page_token;
        }
        anyhow::bail!("MCP capability catalogue exceeds limit")
    }

    async fn resolve(
        &self,
        tenant: &str,
        capability_id: &str,
        version: &str,
    ) -> Result<McpAuthorityDecision> {
        let mut client = self.0.clone();
        let response = timeout(
            AUTHORITY_TIMEOUT,
            client.resolve_executable_capability(
                proto::ResolveExecutableCapabilityRequest {
                    tenant_id: tenant.into(),
                    capability_id: capability_id.into(),
                    capability_version: Some(version.into()),
                },
            ),
        )
        .await
        .context("MCP capability resolution deadline exceeded")?
        .context("MCP capability authority unavailable")?
        .into_inner();
        decision(response, capability_id, version)
    }
}

fn available_release(
    response: proto::ExecutableCapabilityResolution,
) -> Result<Option<((String, String), McpAvailability)>> {
    let Some(version) = response.capability_version.clone() else {
        return Ok(None);
    };
    let id = response.capability_id.clone();
    match decision(response, &id, &version)? {
        McpAuthorityDecision::Active(_) => {
            Ok(Some(((id, version), McpAvailability::Active)))
        },
        McpAuthorityDecision::Unmanaged => {
            Ok(Some(((id, version), McpAvailability::Unmanaged)))
        },
        McpAuthorityDecision::Denied => Ok(None),
    }
}

fn decision(
    response: proto::ExecutableCapabilityResolution,
    capability_id: &str,
    version: &str,
) -> Result<McpAuthorityDecision> {
    ensure!(
        response.capability_id == capability_id &&
            response.capability_version.as_deref() == Some(version),
        "MCP capability authority mismatch"
    );
    match proto::ExecutableCapabilityState::try_from(response.state)? {
        proto::ExecutableCapabilityState::Unmanaged => {
            ensure!(
                response.activation_revision.is_none() &&
                    response.release.is_none(),
                "Ambiguous unmanaged MCP authority"
            );
            Ok(McpAuthorityDecision::Unmanaged)
        },
        proto::ExecutableCapabilityState::Active => {
            let release = response.release.context("Missing MCP release")?;
            ensure!(
                release.capability_id == capability_id &&
                    release.capability_version == version,
                "MCP release does not match the requested capability"
            );
            let Some(proto::executable_capability_release::Binding::McpTool(
                binding,
            )) = release.binding
            else {
                return Ok(McpAuthorityDecision::Denied);
            };
            let revision = response
                .activation_revision
                .as_deref()
                .context("Missing MCP activation revision")?;
            let revision = parse_activation_revision(revision)
                .context("Invalid MCP activation revision")?;
            ensure!(
                binding.artifact_sha256.len() == 64 &&
                    binding.artifact_sha256.bytes().all(|byte| {
                        byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
                    }),
                "Invalid MCP release identity"
            );
            Ok(McpAuthorityDecision::Active(McpBindingApproval {
                descriptor: RegisteredMcpDescriptor {
                    capability_id: release.capability_id,
                    capability_version: release.capability_version,
                    artifact_sha256: binding.artifact_sha256,
                    activation_revision: revision,
                    workload_alias: binding.workload_alias,
                    audience: binding.audience,
                    tools: registered_tools(binding.tools)?,
                },
                scopes: binding.required_scopes,
            }))
        },
        proto::ExecutableCapabilityState::Inactive |
        proto::ExecutableCapabilityState::Revoked |
        proto::ExecutableCapabilityState::Unapproved |
        proto::ExecutableCapabilityState::Resume |
        proto::ExecutableCapabilityState::Unspecified => {
            Ok(McpAuthorityDecision::Denied)
        },
    }
}

fn registered_tools(
    contracts: Vec<proto::McpToolContract>,
) -> Result<Vec<RegisteredMcpTool>> {
    ensure!(
        (1..=64).contains(&contracts.len()),
        "Invalid MCP release tool count"
    );
    let mut names = BTreeSet::new();
    ensure!(
        contracts
            .iter()
            .all(|tool| names.insert(tool.name.as_str())),
        "Repeated MCP release tool identifier"
    );
    contracts
        .into_iter()
        .map(|tool| {
            ensure!(
                (1..=128).contains(&tool.name.len()) &&
                    (1..=4096).contains(&tool.description.len()) &&
                    tool.input_schema_json.len() <= 16 * 1024 &&
                    tool.output_schema_json
                        .as_ref()
                        .is_none_or(|schema| schema.len() <= 16 * 1024),
                "Invalid MCP release tool schema"
            );
            let input_schema: serde_json::Map<String, serde_json::Value> =
                serde_json::from_slice(&tool.input_schema_json)?;
            ensure!(
                input_schema.get("type").and_then(serde_json::Value::as_str) ==
                    Some("object"),
                "Invalid MCP input schema"
            );
            Ok(RegisteredMcpTool {
                name: tool.name,
                description: tool.description,
                input_schema,
                output_schema: tool
                    .output_schema_json
                    .as_deref()
                    .map(serde_json::from_slice)
                    .transpose()?,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn discovery_and_grant_require_the_exact_active_typed_release()
    -> Result<()> {
        let revision = uuid::Uuid::new_v4();
        let response = proto::ExecutableCapabilityResolution {
            release_sha256: None,
            installation_json: None,
            installation_id: None,
            installation_version: None,
            ontology_generation: None,
            marketplace_json: None,
            capability_id: "signalprobe.mcp.find".into(),
            capability_version: Some("7.2.1".into()),
            activation_revision: Some(revision.to_string()),
            state: proto::ExecutableCapabilityState::Active.into(),
            kind: proto::ExecutableCapabilityKind::McpTool.into(),
            release: Some(proto::ExecutableCapabilityRelease {
                frontend_json: None,
                capability_id: "signalprobe.mcp.find".into(),
                capability_version: "7.2.1".into(),
                binding: Some(
                    proto::executable_capability_release::Binding::McpTool(
                        proto::McpToolBinding {
                            artifact_sha256: "a".repeat(64),
                            workload_alias: "signalprobe-v721".into(),
                            audience: "https://mcp.example/signalprobe/mcp"
                                .into(),
                            required_scopes: vec!["signals:read".into()],
                            tools: vec![proto::McpToolContract {
                                name: "count_signals".into(),
                                description: "Count signals.".into(),
                                input_schema_json: br#"{"type":"object"}"#
                                    .to_vec(),
                                output_schema_json: Some(
                                    br#"{"type":"object"}"#.to_vec(),
                                ),
                            }],
                        },
                    ),
                ),
            }),
        };

        assert_eq!(
            available_release(response.clone())?,
            Some((
                ("signalprobe.mcp.find".into(), "7.2.1".into()),
                McpAvailability::Active
            ))
        );
        let McpAuthorityDecision::Active(approval) =
            decision(response.clone(), "signalprobe.mcp.find", "7.2.1")?
        else {
            anyhow::bail!("Expected a live Registry approval");
        };
        assert_eq!(approval.scopes, ["signals:read"]);
        assert_eq!(approval.descriptor.activation_revision, revision);
        assert_eq!(approval.descriptor.workload_alias, "signalprobe-v721");
        let descriptor = serde_json::to_value(&approval.descriptor)?;
        assert_eq!(
            descriptor,
            serde_json::json!({
                "capability_id": "signalprobe.mcp.find",
                "capability_version": "7.2.1",
                "artifact_sha256": "a".repeat(64),
                "activation_revision": revision,
                "workload_alias": "signalprobe-v721",
                "audience": "https://mcp.example/signalprobe/mcp",
                "tools": [{
                    "name": "count_signals",
                    "description": "Count signals.",
                    "input_schema": {"type": "object"},
                    "output_schema": {"type": "object"},
                }],
            }),
        );
        assert!(
            decision(response.clone(), "signalprobe.mcp.find", "7.2.2")
                .is_err()
        );

        let mut revoked = response;
        revoked.state = proto::ExecutableCapabilityState::Revoked.into();
        revoked.release = None;
        assert_eq!(available_release(revoked)?, None);
        Ok(())
    }

    #[test]
    fn revocation_and_unknown_do_not_restore_legacy_mcp_authority()
    -> Result<()> {
        let response = |state: proto::ExecutableCapabilityState| {
            proto::ExecutableCapabilityResolution {
                state: state.into(),
                capability_id: "signalprobe.mcp.find".into(),
                capability_version: Some("7.2.1".into()),
                ..Default::default()
            }
        };
        for state in [
            proto::ExecutableCapabilityState::Inactive,
            proto::ExecutableCapabilityState::Revoked,
            proto::ExecutableCapabilityState::Unapproved,
            proto::ExecutableCapabilityState::Resume,
            proto::ExecutableCapabilityState::Unspecified,
        ] {
            assert!(matches!(
                decision(response(state), "signalprobe.mcp.find", "7.2.1")?,
                McpAuthorityDecision::Denied
            ));
        }
        assert!(matches!(
            decision(
                response(proto::ExecutableCapabilityState::Unmanaged),
                "signalprobe.mcp.find",
                "7.2.1"
            )?,
            McpAuthorityDecision::Unmanaged
        ));
        assert!(
            decision(
                response(proto::ExecutableCapabilityState::Unmanaged),
                "signalprobe.mcp.other",
                "7.2.1"
            )
            .is_err()
        );
        Ok(())
    }
}
