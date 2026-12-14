//! Registry transport for authorized executable-capability administration.

use galadril_registry::domain::marketplace::InstallationValues;
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    SetExecutableCapabilityActivationRequest,
};
use tonic::Code;

use super::registry_executables::installation_identity;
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
                    desired_state: if request.resume_installation() {
                        ExecutableCapabilityState::Resume.into()
                    } else {
                        desired_state.into()
                    },
                    expected_activation_revision: request
                        .expected_activation_revision()
                        .map(|revision| revision.to_string()),
                    actor_id: actor_id.to_owned(),
                    installation_json: request
                        .installation_json()
                        .map(str::to_owned),
                    expected_release_sha256: request
                        .expected_release_sha256()
                        .map(str::to_owned),
                    replaces_version: request
                        .replacement()
                        .map(|previous| previous.version.to_owned()),
                    replaces_revision: request
                        .replacement()
                        .map(|previous| previous.revision.to_string()),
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
    if request.expected_release_sha256().is_some_and(|expected| {
        answer.release_sha256.as_deref() != Some(expected)
    }) {
        return Err(CapabilityActivationError::Unavailable);
    }
    if let Some(submitted) = request.installation_json() {
        let confirmed = answer.installation_json.as_deref().unwrap_or("{}");
        let confirmed = InstallationValues::parse(confirmed)
            .map_err(|_| CapabilityActivationError::Unavailable)?;
        let submitted = InstallationValues::parse(submitted)
            .map_err(|_| CapabilityActivationError::Unavailable)?;
        if confirmed != submitted {
            return Err(CapabilityActivationError::Unavailable);
        }
    }

    let activation_revision = answer
        .activation_revision
        .as_deref()
        .and_then(parse_activation_revision)
        .ok_or(CapabilityActivationError::Unavailable)?;
    let identity = installation_identity(answer)
        .map_err(|_| CapabilityActivationError::Unavailable)?;
    if request.resume_installation() &&
        (request.expected_activation_revision() ==
            Some(activation_revision) ||
            identity.is_none_or(|(id, _)| id == activation_revision))
    {
        return Err(CapabilityActivationError::Unavailable);
    }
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
            installation_json: None,
            installation_id: None,
            installation_version: None,
            ontology_generation: None,
            release_sha256: None,
            marketplace_json: None,
            capability_id: request.capability_id().to_owned(),
            capability_version: Some(request.capability_version().to_owned()),
            state: ExecutableCapabilityState::Active.into(),
            kind: galadril_registry::proto::ExecutableCapabilityKind::AlgorithmProposal.into(),
            release: Some(ExecutableCapabilityRelease {
                frontend_json: None,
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
        let resume = CapabilityActivationRequest::new(
            request.capability_id(),
            request.capability_version(),
            CapabilityActivationState::Active,
            Some("11111111-1111-4111-8111-111111111111"),
        )?
        .with_recovery(true)?;
        let confirm = |row: &ExecutableCapabilityResolution| {
            exact_receipt(row, resume, ExecutableCapabilityState::Active)
        };
        assert!(confirm(&reply).is_err());
        reply.installation_version = Some("7.0.0".into());
        reply.installation_id = reply.activation_revision.clone();
        assert!(confirm(&reply).is_err());
        reply.installation_id =
            Some("22222222-2222-4222-8222-222222222222".into());
        assert!(confirm(&reply).is_ok());
        let digest = "a".repeat(64);
        let configured = request.with_installation(
            Some(r#"{"batch":2}"#),
            Some(&digest),
            None,
            None,
        )?;
        reply.release_sha256 = Some(digest.clone());
        assert!(
            exact_receipt(
                &reply,
                configured,
                ExecutableCapabilityState::Active
            )
            .is_err()
        );
        reply.installation_json = Some(r#"{"batch":2}"#.into());
        assert!(
            exact_receipt(
                &reply,
                configured,
                ExecutableCapabilityState::Active
            )
            .is_ok()
        );
        reply.release_sha256 = Some("b".repeat(64));
        assert!(
            exact_receipt(
                &reply,
                configured,
                ExecutableCapabilityState::Active
            )
            .is_err()
        );
        reply.installation_json = None;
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
