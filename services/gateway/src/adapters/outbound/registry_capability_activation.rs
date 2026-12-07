//! Registry transport for authorized executable-capability administration.

use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    SetExecutableCapabilityActivationRequest,
};
use tonic::Code;

use crate::application::ports::capability_activation::{
    CapabilityActivation, CapabilityActivationError,
    CapabilityActivationReceipt, CapabilityActivationRequest,
    CapabilityActivationState, parse_activation_revision,
};

#[async_trait::async_trait]
impl CapabilityActivation for RegistryClient {
    async fn set_activation(
        &self,
        tenant_id: &str,
        actor_id: &str,
        request: CapabilityActivationRequest<'_>,
    ) -> Result<CapabilityActivationReceipt, CapabilityActivationError> {
        let desired_state = match request.state() {
            CapabilityActivationState::Active => {
                ExecutableCapabilityState::Active
            },
            CapabilityActivationState::Revoked => {
                ExecutableCapabilityState::Revoked
            },
        };
        let answer = self
            .clone()
            .set_executable_capability_activation(
                SetExecutableCapabilityActivationRequest {
                    tenant_id: tenant_id.to_owned(),
                    capability_id: request.capability_id().to_owned(),
                    capability_version: request
                        .capability_version()
                        .to_owned(),
                    desired_state: desired_state.into(),
                    expected_activation_revision: request
                        .expected_activation_revision()
                        .map(|revision| revision.to_string()),
                    actor_id: actor_id.to_owned(),
                },
            )
            .await
            .map_err(|status| match status.code() {
                Code::Aborted => CapabilityActivationError::Conflict,
                Code::InvalidArgument | Code::NotFound => {
                    CapabilityActivationError::InvalidSelection
                },
                _ => CapabilityActivationError::Unavailable,
            })?
            .into_inner();

        exact_receipt(&answer, request, desired_state)
    }
}

fn exact_receipt(
    answer: &ExecutableCapabilityResolution,
    request: CapabilityActivationRequest<'_>,
    desired_state: ExecutableCapabilityState,
) -> Result<CapabilityActivationReceipt, CapabilityActivationError> {
    let release_confirmed = match request.state() {
        CapabilityActivationState::Active => {
            answer.release.as_ref().is_some_and(|release| {
                release.capability_id == request.capability_id() &&
                    release.capability_version ==
                        request.capability_version() &&
                    release.binding.is_some()
            })
        },
        CapabilityActivationState::Revoked => answer.release.is_none(),
    };
    if answer.capability_id != request.capability_id() ||
        answer.capability_version.as_deref() !=
            Some(request.capability_version()) ||
        answer.state != i32::from(desired_state) ||
        !release_confirmed
    {
        return Err(CapabilityActivationError::Unavailable);
    }

    let activation_revision = answer
        .activation_revision
        .as_deref()
        .and_then(parse_activation_revision)
        .ok_or(CapabilityActivationError::Unavailable)?;
    Ok(CapabilityActivationReceipt {
        activation_revision,
    })
}

#[cfg(test)]
mod tests {
    use galadril_registry::proto::executable_capability_release::Binding;
    use galadril_registry::proto::{
        AlgorithmProposalBinding, ExecutableCapabilityRelease,
    };

    use super::*;

    #[test]
    fn plugin_activation_rejects_mismatched_registry_resolution()
    -> Result<(), CapabilityActivationError> {
        let request = CapabilityActivationRequest::new(
            "signalprobe.algorithm.count",
            "7.2.1+build",
            CapabilityActivationState::Active,
            None,
        )?;
        let mut reply = ExecutableCapabilityResolution {
            capability_id: request.capability_id().to_owned(),
            capability_version: Some(request.capability_version().to_owned()),
            state: ExecutableCapabilityState::Active.into(),
            kind: galadril_registry::proto::ExecutableCapabilityKind::AlgorithmProposal.into(),
            release: Some(ExecutableCapabilityRelease {
                capability_id: request.capability_id().to_owned(),
                capability_version: request.capability_version().to_owned(),
                binding: Some(Binding::AlgorithmProposal(
                    AlgorithmProposalBinding::default(),
                )),
            }),
            activation_revision: Some(
                "a41e1633-2b46-42cd-9aef-2a54e68f606a".to_owned(),
            ),
        };
        let success =
            exact_receipt(&reply, request, ExecutableCapabilityState::Active)?;
        assert_eq!(
            Some(success.activation_revision.to_string()),
            reply.activation_revision
        );
        reply.capability_version = Some("7.2.2".to_owned());
        assert!(
            exact_receipt(&reply, request, ExecutableCapabilityState::Active)
                .is_err()
        );
        reply.capability_version =
            Some(request.capability_version().to_owned());
        reply.release = None;
        assert!(
            exact_receipt(&reply, request, ExecutableCapabilityState::Active)
                .is_err()
        );
        reply.state = ExecutableCapabilityState::Revoked.into();
        let revoked = CapabilityActivationRequest::new(
            request.capability_id(),
            request.capability_version(),
            CapabilityActivationState::Revoked,
            None,
        )?;
        assert!(
            exact_receipt(&reply, revoked, ExecutableCapabilityState::Revoked)
                .is_ok()
        );
        reply.activation_revision = None;
        assert!(
            exact_receipt(&reply, revoked, ExecutableCapabilityState::Revoked)
                .is_err()
        );
        Ok(())
    }
}
