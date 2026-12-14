//! One signed connector login for an exact live entity and destination.

use anyhow::{Context, Result, ensure};
use chrono::Timelike as _;
use secrecy::ExposeSecret as _;
use serde::Deserialize;
use uuid::Uuid;

use super::Vault;
use crate::application::ports::extension::{
    CredentialGrant, ExtensionServices, ServiceBinding,
};
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::executable_capabilities::ExecutableCapability;
use crate::application::usecases::extension_frontend::FrontendRelease;
use crate::application::usecases::instances::{Installation, InstanceService};
use crate::application::usecases::pengolo::Principal;
use crate::application::usecases::pipelines::PipelineService;
use crate::domain::plugin_vault::{Handle, Scope};

/// Scoped application dependencies for the private credential handoff.
pub(crate) struct Connector<'a> {
    pub(crate) extension: &'a ExtensionServices,
    pub(crate) pipelines: &'a PipelineService,
    pub(crate) instances: &'a InstanceService,
    pub(crate) vault: &'a Vault,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Attempt {
    request_id: String,
    issued_at: i64,
    context: Connection,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Connection {
    tenant: String,
    user: String,
    activation_revision: String,
    workspace_id: String,
    resource_id: String,
    resource_revision: u64,
    slot: String,
    operation: String,
    destination: String,
    reference: String,
    revision: i64,
}

impl Connection {
    async fn authorize(
        &self,
        services: &Connector<'_>,
        binding: &ServiceBinding,
        context: &QueryContext,
    ) -> Result<FrontendRelease> {
        ensure!(binding.represents(&self.tenant, &self.user), "Wrong actor");
        let revision = Uuid::parse_str(&self.activation_revision)?;
        ensure!(
            !revision.is_nil() &&
                revision.to_string() == self.activation_revision,
            "Wrong activation"
        );
        let pipelines = services.pipelines;
        let activation = pipelines
            .require_active_callback_source(
                &self.tenant,
                &binding.capability,
                &binding.version,
            )
            .await
            .map_err(|_| anyhow::anyhow!("Inactive workload"))?;
        ensure!(activation == revision, "Mismatched source revision");
        let release = pipelines
            .require_frontend_release(
                &self.tenant,
                &self.user,
                context,
                ExecutableCapability {
                    id: &binding.capability,
                    version: Some(&binding.version),
                },
                revision,
            )
            .await
            .map_err(|_| anyhow::anyhow!("Inactive release"))?;
        ensure!(
            release.capability_id == binding.capability &&
                release.version == binding.version &&
                release.revision == revision &&
                binding.permits_credential(&CredentialGrant {
                    installation_id: release.installation_id.to_string(),
                    workspace_id: self.workspace_id.clone(),
                    resource_id: self.resource_id.clone(),
                    slot: self.slot.clone(),
                    operation: self.operation.clone(),
                    destination: self.destination.clone(),
                }),
            "Unapproved credential use"
        );
        Ok(release)
    }

    async fn check_resource(
        &self,
        services: &Connector<'_>,
        release: &FrontendRelease,
        context: &QueryContext,
    ) -> Result<()> {
        let actor = Principal {
            tenant: &self.tenant,
            user: &self.user,
            context,
        };
        let selection = Installation {
            capability_id: release.capability_id.clone(),
            version: release.version.clone(),
            revision: self.activation_revision.clone(),
            workspace_id: self.workspace_id.clone(),
        };
        let business = services
            .instances
            .active_root(
                &actor,
                &selection,
                &self.resource_id,
                self.resource_revision,
                release.installation_id,
            )
            .await?;
        ensure!(
            release.frontend.business_context() == Some(&business),
            "Changed release"
        );
        Ok(())
    }
}

impl Connector<'_> {
    /// Verify the workload proof before parsing the signed body. Recheck the
    /// GOL entity after committing the one-use receipt.
    ///
    /// # Errors
    /// Fails closed on ambiguous workloads, stale revisions and policy loss.
    pub(crate) async fn handoff(
        &self,
        signature: &[u8; 32],
        body: &[u8],
    ) -> Result<Vec<u8>> {
        ensure!(body.len() <= 4096, "Oversized connector request");
        let (binding, key) = self
            .extension
            .credential_route(body, signature)
            .context("Unknown workload")?;
        let attempt: Attempt = serde_json::from_slice(body)?;
        let fresh = || {
            (0..=30).contains(
                &chrono::Utc::now()
                    .timestamp()
                    .saturating_sub(attempt.issued_at),
            )
        };
        ensure!(fresh(), "Expired proof");
        let request = Uuid::parse_str(&attempt.request_id)?;
        let connection = &attempt.context;
        let handle =
            Handle::parse(&connection.reference, connection.revision)?;
        let context = QueryContext {
            region: Some(
                binding
                    .workload_region()
                    .context("Missing workload region")?
                    .to_owned(),
            ),
            request_id: request.to_string(),
            hour_utc: i64::from(chrono::Utc::now().hour()),
            ..Default::default()
        };
        let release = connection.authorize(self, binding, &context).await?;
        let requirement = release
            .frontend
            .business_context()
            .and_then(|business| {
                business.vault.iter().find(|r| r.slot == connection.slot)
            })
            .context("Missing credential slot")?;
        let scope = Scope {
            tenant: &connection.tenant,
            owner: &connection.user,
            capability: &release.capability_id,
            version: &release.installation_version,
            installation: release.installation_id,
            workspace: Uuid::parse_str(&connection.workspace_id)?,
            resource: Uuid::parse_str(&connection.resource_id)?,
            slot: &connection.slot,
        };
        connection.check_resource(self, &release, &context).await?;
        let pending = self
            .vault
            .use_credential(
                &scope,
                requirement,
                handle,
                request,
                key.expose_secret(),
                body,
            )
            .await?;
        drop(key);
        // Recheck identity, exact activation and grant after the audit commit.
        connection.check_resource(self, &release, &context).await?;
        let sealed = pending.deliver().await?;
        ensure!(fresh(), "Expired proof");
        Ok(sealed)
    }
}
