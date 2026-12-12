//! Resolution of a plugin installation never takes tenant or owner from input.

use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::{DefinitionPin, Instance, Validated};
use galadril_registry::domain::frontend::BusinessContext;
use serde_json::Value;

use super::service::{Installation, canonical_id};
use crate::application::ports::capability_activation::{
    CapabilityActivationRequest, CapabilityActivationState,
};
use crate::application::usecases::executable_capabilities::ExecutableCapability;
use crate::application::usecases::gol::GolService;
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::{PengoloService, Principal};
use crate::application::usecases::pipelines::PipelineService;

#[async_trait::async_trait]
pub(super) trait Authority: Send + Sync {
    async fn release(
        &self,
        actor: &Principal<'_>,
        selection: &Installation,
    ) -> Result<BusinessContext>;
    async fn describe(
        &self,
        actor: &Principal<'_>,
        ontology: &str,
        symbol: &str,
    ) -> Result<(DefinitionPin, Value)>;
    async fn admit(
        &self,
        actor: &Principal<'_>,
        instance: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated>;
    async fn document(
        &self,
        actor: &Principal<'_>,
        workspace_id: &str,
        id: &str,
    ) -> Result<()>;
}

pub(super) struct LiveAuthority {
    pub(super) gol: Arc<GolService>,
    pub(super) pipelines: Arc<PipelineService>,
    pub(super) pengolo: Arc<PengoloService>,
}

#[async_trait::async_trait]
impl Authority for LiveAuthority {
    async fn release(
        &self,
        actor: &Principal<'_>,
        selection: &Installation,
    ) -> Result<BusinessContext> {
        let revision = CapabilityActivationRequest::new(
            &selection.capability_id,
            &selection.version,
            CapabilityActivationState::Active,
            Some(&selection.revision),
        )
        .map_err(|_| anyhow::anyhow!("Invalid activation"))?
        .expected_activation_revision()
        .context("Missing activation")?;
        let reference = ExecutableCapability {
            id: &selection.capability_id,
            version: Some(&selection.version),
        };
        let approved = self
            .pipelines
            .require_frontend_release(
                actor.tenant,
                actor.user,
                actor.context,
                reference,
                revision,
            )
            .await?;
        ensure!(
            approved.capability_id == selection.capability_id &&
                approved.version == selection.version,
            "Wrong release"
        );
        approved
            .frontend
            .business_context()
            .cloned()
            .context("Missing business context")
    }

    async fn describe(
        &self,
        actor: &Principal<'_>,
        ontology: &str,
        symbol: &str,
    ) -> Result<(DefinitionPin, Value)> {
        let (pin, schema) = self
            .gol
            .instance_definition(
                actor.tenant,
                actor.user,
                actor.context,
                ontology,
                symbol,
            )
            .await?;
        Ok((pin, serde_json::to_value(schema)?))
    }

    async fn admit(
        &self,
        actor: &Principal<'_>,
        instance: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        self.gol
            .admit_instance(
                actor.tenant,
                actor.user,
                actor.context,
                instance,
                operation,
            )
            .await
    }

    async fn document(
        &self,
        actor: &Principal<'_>,
        workspace_id: &str,
        id: &str,
    ) -> Result<()> {
        self.pengolo
            .require_instance_document(
                actor,
                &canonical_id(workspace_id)?.simple().to_string(),
                id,
            )
            .await
    }
}
