//! Authorize and audit executable-capability administration.

use anyhow::Result;
use serde_json::json;

use super::IamAdminService;
use crate::application::ports::capability_activation::{
    CapabilityActivationError, CapabilityActivationReceipt,
    CapabilityActivationRequest, CapabilityActivationState,
};
use crate::application::usecases::audit::{AuditAction, AuditTarget};
use crate::application::usecases::authorization::QueryContext;

impl IamAdminService {
    /// Changes a version's activation under a verified tenant administrator.
    ///
    /// The caller supplies the tenant and actor from its authenticated user
    /// context. The request carries only the release, state, and precondition.
    ///
    /// # Errors
    /// Rejects denied administration, unavailable Registry, an unknown
    /// release, a stale activation revision or unavailable audit evidence.
    pub async fn set_executable_capability_activation(
        &self,
        tenant_id: &str,
        caller_user_id: &str,
        context: &QueryContext,
        request: CapabilityActivationRequest<'_>,
    ) -> Result<CapabilityActivationReceipt> {
        let desired_state = match request.state() {
            CapabilityActivationState::Active => "active",
            CapabilityActivationState::Revoked => "revoked",
        };
        let resource_id = format!(
            "{}/{}",
            request.capability_id(),
            request.capability_version()
        );
        let mut target = AuditTarget::new(
            AuditAction::SetExecutableCapabilityActivation,
            "executable_capability",
            resource_id,
        )
        .with_details(json!({
            "desired_state": desired_state,
            "expected_release_sha256": request.expected_release_sha256(),
            "installation_submitted": request.installation_json().is_some(),
            "resume_installation": request.resume_installation(),
            "replacement": request.replacement().map(|previous| json!({
                "version": previous.version,
                "revision": previous.revision.to_string(),
            })),
        }));
        if let Some(expected) = request.expected_activation_revision() {
            target = target.with_revision_id(expected.to_string());
        }
        let operation = self
            .begin_authorized_operation(
                tenant_id,
                caller_user_id,
                context,
                target,
            )
            .await?;

        let result = if let Some(registry) = &self.capability_activation {
            registry
                .set_activation(tenant_id, caller_user_id, request)
                .await
        } else {
            Err(CapabilityActivationError::Unavailable)
        };
        match result {
            Ok(receipt) => {
                operation
                    .succeeded_with_revision_id(
                        receipt.activation_revision.to_string(),
                    )
                    .await?;
                Ok(receipt)
            },
            Err(error) => {
                operation
                    .failed(match error {
                        CapabilityActivationError::InvalidSelection => {
                            "activation_rejected"
                        },
                        CapabilityActivationError::Conflict => {
                            "activation_conflict"
                        },
                        CapabilityActivationError::Unavailable => {
                            "activation_unconfirmed"
                        },
                    })
                    .await?;
                Err(error.into())
            },
        }
    }
}

#[cfg(test)]
#[path = "capability_activation_tests.rs"]
mod tests;
