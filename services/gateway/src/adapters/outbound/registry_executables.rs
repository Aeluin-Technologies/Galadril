//! Resolves executable activation through the Gateway-authenticated Registry
//! client.

use anyhow::{Context, Result, ensure};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::executable_capability_release::Binding;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    ResolveExecutableCapabilityRequest,
};
use uuid::{Uuid, Variant, Version};

use crate::application::usecases::executable_capabilities::{
    AlgorithmProposal, ExecutableCapability, ExecutableCapabilityAuthority,
    ExecutableClass,
};

#[async_trait::async_trait]
impl ExecutableCapabilityAuthority for RegistryClient {
    async fn classify(
        &self,
        tenant: &str,
        capability: ExecutableCapability<'_>,
    ) -> Result<ExecutableClass> {
        let resolution = self
            .clone()
            .resolve_executable_capability(
                ResolveExecutableCapabilityRequest {
                    tenant_id: tenant.to_owned(),
                    capability_id: capability.id.to_owned(),
                    capability_version: capability.version.map(str::to_owned),
                },
            )
            .await
            .context("Executable capability authority unavailable")?
            .into_inner();
        classify_resolution(capability, resolution)
    }
}

fn classify_resolution(
    expected: ExecutableCapability<'_>,
    resolution: ExecutableCapabilityResolution,
) -> Result<ExecutableClass> {
    ensure!(
        resolution.capability_id == expected.id &&
            resolution.capability_version.as_deref() == expected.version,
        "Executable capability identity conflict"
    );
    match ExecutableCapabilityState::try_from(resolution.state) {
        Ok(ExecutableCapabilityState::Unmanaged)
            if resolution.release.is_none() &&
                resolution.activation_revision.is_none() =>
        {
            Ok(ExecutableClass::Unmanaged)
        },
        Ok(ExecutableCapabilityState::Active) => {
            let release = resolution
                .release
                .context("Approved executable release unavailable")?;
            ensure!(
                release.capability_id == expected.id &&
                    Some(release.capability_version.as_str()) ==
                        expected.version,
                "Approved executable release unavailable"
            );
            let revision = resolution
                .activation_revision
                .as_deref()
                .context("Executable activation revision unavailable")?;
            let activation_revision = Uuid::parse_str(revision)
                .context("Invalid executable activation revision")?;
            ensure!(
                activation_revision.get_version() == Some(Version::Random) &&
                    activation_revision.get_variant() == Variant::RFC4122 &&
                    activation_revision
                        .hyphenated()
                        .encode_lower(&mut Uuid::encode_buffer()) ==
                        revision,
                "Invalid executable activation revision"
            );
            let Some(Binding::AlgorithmProposal(binding)) = release.binding
            else {
                anyhow::bail!("Approved executable binding unavailable");
            };
            ensure!(
                binding.projection_version == 1 &&
                    binding.artifact_sha256.len() == 64 &&
                    binding
                        .artifact_sha256
                        .bytes()
                        .all(|byte| byte.is_ascii_digit() ||
                            (b'a'..=b'f').contains(&byte)) &&
                    !binding.input_path.is_empty() &&
                    !binding.output_key.is_empty(),
                "Approved executable binding unavailable"
            );
            Ok(ExecutableClass::Approved {
                activation_revision,
                binding: AlgorithmProposal {
                    artifact_sha256: binding.artifact_sha256,
                    projection_version: binding.projection_version,
                    input_path: binding.input_path,
                    output_key: binding.output_key,
                },
            })
        },
        _ => anyhow::bail!("Executable capability unavailable"),
    }
}

#[cfg(test)]
mod tests {
    use galadril_registry::proto::{
        AlgorithmProposalBinding, ExecutableCapabilityRelease,
    };
    use serde_json::json;

    use super::*;

    #[test]
    fn registry_executable_resolution_requires_explicit_unmanaged_state()
    -> Result<()> {
        let requested = ExecutableCapability {
            id: "fixture.algorithm.legacy",
            version: None,
        };
        let legacy = ExecutableCapabilityResolution {
            capability_id: requested.id.into(),
            capability_version: None,
            state: ExecutableCapabilityState::Unmanaged.into(),
            release: None,
            activation_revision: None,
        };
        assert_eq!(
            classify_resolution(requested, legacy.clone())?,
            ExecutableClass::Unmanaged
        );
        assert!(
            classify_resolution(
                requested,
                ExecutableCapabilityResolution {
                    activation_revision: Some("fixture-activation".into()),
                    ..legacy.clone()
                }
            )
            .is_err()
        );
        assert!(
            classify_resolution(
                requested,
                ExecutableCapabilityResolution {
                    state: ExecutableCapabilityState::Unspecified.into(),
                    ..legacy
                }
            )
            .is_err()
        );
        Ok(())
    }

    #[test]
    fn registry_executable_resolution_rejects_revocation_and_binding_mismatch()
    -> Result<()> {
        let requested = ExecutableCapability {
            id: "fixture.algorithm.approved",
            version: Some("1.0.0"),
        };
        let proposal = AlgorithmProposalBinding {
            artifact_sha256: "a".repeat(64),
            projection_version: 1,
            input_path: "data".into(),
            output_key: "count".into(),
        };
        let active = ExecutableCapabilityResolution {
            capability_id: requested.id.into(),
            capability_version: requested.version.map(str::to_owned),
            state: ExecutableCapabilityState::Active.into(),
            activation_revision: Some(
                "11111111-1111-4111-8111-111111111111".into(),
            ),
            release: Some(ExecutableCapabilityRelease {
                capability_id: requested.id.into(),
                capability_version: "1.0.0".into(),
                binding: Some(Binding::AlgorithmProposal(proposal)),
            }),
        };
        let class = classify_resolution(requested, active.clone())?;
        let reactivated = classify_resolution(
            requested,
            ExecutableCapabilityResolution {
                activation_revision: Some(
                    "22222222-2222-4222-8222-222222222222".into(),
                ),
                ..active.clone()
            },
        )?;
        assert_ne!(class, reactivated);

        class.verify_published_binding(Some(&json!({"artifact_sha256":"a".repeat(64),"projection_version":1,"input_path":"data","output_key":"count"})))?;
        assert!(class.verify_published_binding(Some(&json!({"artifact_sha256":"b".repeat(64),"projection_version":1,"input_path":"data","output_key":"count"}))).is_err());
        for state in [
            ExecutableCapabilityState::Inactive,
            ExecutableCapabilityState::Revoked,
            ExecutableCapabilityState::Unapproved,
        ] {
            assert!(
                classify_resolution(
                    requested,
                    ExecutableCapabilityResolution {
                        state: state.into(),
                        ..active.clone()
                    }
                )
                .is_err()
            );
        }
        assert!(
            classify_resolution(
                requested,
                ExecutableCapabilityResolution {
                    capability_version: Some("2.0.0".into()),
                    ..active
                }
            )
            .is_err()
        );
        Ok(())
    }
}
