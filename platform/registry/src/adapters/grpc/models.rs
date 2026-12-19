//! Model profiles are privileged metadata even when they contain only opaque
//! Vault handles. The Gateway authenticates actors and checks administration.

use anyhow::{Context, Result, ensure};
use tonic::{Response, Status};

use super::{RegistryClient, RegistryGrpc, domain_status, internal_status};
use crate::application::ports::revision::RevisionStore;
use crate::domain::identity::valid_tenant;
use crate::domain::models::{Capability, ModelPlan, ModelProfile};
use crate::proto;

const PROFILE_LIMIT: usize = 1024 * 1024;

fn resolution_status(error: anyhow::Error) -> Status {
    if error.is::<crate::application::models::Unconfigured>() {
        return Status::not_found("Model capability not configured");
    }
    let status = domain_status(error);
    if status.code() == tonic::Code::NotFound {
        return Status::failed_precondition("Model resolution unavailable");
    }
    status
}

fn scope(tenant: &str, platform: bool) -> Result<Option<&str>, Status> {
    match (tenant, platform) {
        ("", true) => Ok(None),
        (id, false) if valid_tenant(id) => Ok(Some(id)),
        _ => Err(Status::invalid_argument("Invalid model profile scope")),
    }
}

impl<S: RevisionStore> RegistryGrpc<S> {
    pub(super) async fn read_models(
        &self,
        req: proto::GetModelProfileRequest,
    ) -> Result<Response<proto::ModelProfileView>, Status> {
        let tenant = scope(&req.tenant_id, req.platform)?;
        let (revision, profile) = self
            .registry
            .model_profile(tenant)
            .await
            .map_err(domain_status)?;
        let profile_json = profile
            .as_ref()
            .map(serde_json::to_vec)
            .transpose()
            .map_err(internal_status)?
            .unwrap_or_default();
        Ok(Response::new(proto::ModelProfileView {
            tenant_id: req.tenant_id,
            platform: req.platform,
            revision,
            profile_json,
        }))
    }

    pub(super) async fn save_models(
        &self,
        req: proto::PutModelProfileRequest,
    ) -> Result<Response<proto::ModelProfileView>, Status> {
        let tenant = scope(&req.tenant_id, req.platform)?;
        if req.profile_json.len() > PROFILE_LIMIT ||
            req.author.trim().is_empty() ||
            req.author.len() > 256 ||
            req.author.chars().any(char::is_control)
        {
            return Err(Status::invalid_argument(
                "Invalid model profile request",
            ));
        }
        let profile: ModelProfile = serde_json::from_slice(&req.profile_json)
            .map_err(|_| Status::invalid_argument("Invalid model profile"))?;
        let expected = req.expected_revision.as_deref();
        let profile_json =
            serde_json::to_vec(&profile).map_err(internal_status)?;
        let revision = match tenant {
            Some(id) => {
                self.registry
                    .put_tenant_models(
                        id,
                        expected.ok_or_else(|| {
                            Status::invalid_argument("Missing tenant revision")
                        })?,
                        profile,
                        &req.author,
                    )
                    .await
            },
            None => {
                self.registry
                    .put_platform_models(expected, profile, &req.author)
                    .await
            },
        }
        .map_err(domain_status)?;
        Ok(Response::new(proto::ModelProfileView {
            tenant_id: req.tenant_id,
            platform: req.platform,
            revision,
            profile_json,
        }))
    }

    pub(super) async fn resolve_plan(
        &self,
        req: proto::ResolveModelRequest,
    ) -> Result<Response<proto::ModelResolution>, Status> {
        let capability: Capability =
            serde_json::from_value(serde_json::Value::String(req.capability))
                .map_err(|_| {
                    Status::invalid_argument("Invalid model capability")
                })?;
        let plan = self
            .registry
            .model_plan(&req.tenant_id, capability, &req.slot)
            .await
            .map_err(resolution_status)?;
        let execution_json =
            serde_json::to_vec(&plan).map_err(internal_status)?;
        Ok(Response::new(proto::ModelResolution { execution_json }))
    }
}

impl RegistryClient {
    /// Resolve a scoped model plan for a trusted Gateway operation.
    ///
    /// # Errors
    /// Fails for unauthorized, missing, unavailable or inconsistent bindings.
    pub async fn model_plan(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelPlan> {
        ensure!(
            valid_tenant(tenant) && crate::domain::models::name(slot),
            "Invalid model selection"
        );
        let response = self
            .clone()
            .resolve_model(proto::ResolveModelRequest {
                tenant_id: tenant.to_owned(),
                slot: slot.to_owned(),
                capability: serde_json::to_value(capability)?
                    .as_str()
                    .context("Invalid capability")?
                    .to_owned(),
            })
            .await
            .context("Registry model unavailable")?
            .into_inner();
        let plan: ModelPlan = serde_json::from_slice(&response.execution_json)
            .map_err(|_| anyhow::anyhow!("Invalid Registry model plan"))?;
        plan.verify(tenant, capability, slot)?;
        Ok(plan)
    }
}
