//! Resolves executable activation through the Gateway-authenticated Registry
//! client.

use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::executable_capability_release::Binding;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    ListExecutableCapabilitiesRequest, ListExecutableCapabilitiesResponse,
    ResolveExecutableCapabilityRequest,
};
use tokio::time::{Instant, timeout_at};
use uuid::{Uuid, Variant, Version};

use crate::application::usecases::executable_capabilities::{
    AlgorithmProposal, AvailableExecutableVersions, ExecutableCapability,
    ExecutableCapabilityAuthority, ExecutableClass, SourceReleaseContract,
};

const DISCOVERY_PAGE_SIZE: u32 = 100;
const DISCOVERY_MAX_PAGES: usize = 8;
const DISCOVERY_TIMEOUT: Duration = Duration::from_secs(10);

#[async_trait::async_trait]
impl ExecutableCapabilityAuthority for RegistryClient {
    async fn available_versions(
        &self,
        tenant: &str,
    ) -> Result<AvailableExecutableVersions> {
        let mut client = self.clone();
        let mut available = AvailableExecutableVersions::new();
        let mut page_token = None;
        let mut previous = None;
        let deadline = Instant::now() + DISCOVERY_TIMEOUT;
        for _ in 0..DISCOVERY_MAX_PAGES {
            let page = timeout_at(
                deadline,
                client.list_executable_capabilities(
                    ListExecutableCapabilitiesRequest {
                        tenant_id: tenant.to_owned(),
                        limit: DISCOVERY_PAGE_SIZE,
                        page_token: page_token.take(),
                    },
                ),
            )
            .await
            .context("Executable capability discovery deadline exceeded")?
            .context("Executable capability discovery unavailable")?
            .into_inner();
            page_token =
                collect_available(&mut available, &mut previous, page)?;
            if page_token.is_none() {
                return Ok(available);
            }
        }
        anyhow::bail!("Executable capability discovery exceeds page limit")
    }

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

fn release_key(
    resolution: &ExecutableCapabilityResolution,
) -> (&str, Option<&str>) {
    (
        &resolution.capability_id,
        resolution.capability_version.as_deref(),
    )
}

fn collect_available(
    available: &mut AvailableExecutableVersions,
    previous: &mut Option<(String, Option<String>)>,
    page: ListExecutableCapabilitiesResponse,
) -> Result<Option<String>> {
    let rows = page.capabilities;
    ensure!(
        rows.len() <= usize::try_from(DISCOVERY_PAGE_SIZE)?,
        "Invalid executable capability page size"
    );
    ensure!(
        rows.first().is_none_or(|first| previous.as_ref().is_none_or(|(id, version)| {
            (id.as_str(), version.as_deref()) < release_key(first)
        })) && rows.windows(2).all(|pair| matches!(pair, [left, right] if release_key(left) < release_key(right))),
        "Invalid executable capability page order"
    );
    if let Some(token) = &page.next_page_token {
        let (id, version) = rows
            .last()
            .map(release_key)
            .context("Missing executable capability page boundary")?;
        ensure!(
            token == &format!("{id}/{}", version.unwrap_or_default()),
            "Invalid executable capability page token"
        );
        *previous = Some((id.into(), version.map(str::to_owned)));
    }

    for row in rows {
        match ExecutableCapabilityState::try_from(row.state)? {
            ExecutableCapabilityState::Active => {
                confirm_active_release(
                    ExecutableCapability {
                        id: &row.capability_id,
                        version: row.capability_version.as_deref(),
                    },
                    &row,
                )?;
            },
            ExecutableCapabilityState::Unmanaged => ensure!(
                row.release.is_none() && row.activation_revision.is_none(),
                "Invalid unmanaged executable capability"
            ),
            ExecutableCapabilityState::Inactive |
            ExecutableCapabilityState::Revoked |
            ExecutableCapabilityState::Unapproved => continue,
            ExecutableCapabilityState::Unspecified => {
                anyhow::bail!("Unclassified executable capability")
            },
        }
        available
            .entry(row.capability_id)
            .or_default()
            .insert(row.capability_version);
    }
    Ok(page.next_page_token)
}

fn confirm_active_release(
    expected: ExecutableCapability<'_>,
    resolution: &ExecutableCapabilityResolution,
) -> Result<Uuid> {
    let release = resolution
        .release
        .as_ref()
        .context("Approved executable release unavailable")?;
    ensure!(
        release.capability_id == expected.id &&
            Some(release.capability_version.as_str()) == expected.version &&
            release.binding.is_some(),
        "Approved executable release unavailable"
    );
    let revision = resolution
        .activation_revision
        .as_deref()
        .context("Executable activation revision unavailable")?;
    let parsed = Uuid::parse_str(revision)
        .context("Invalid executable activation revision")?;
    ensure!(
        parsed.get_version() == Some(Version::Random) &&
            parsed.get_variant() == Variant::RFC4122 &&
            parsed.hyphenated().encode_lower(&mut Uuid::encode_buffer()) ==
                revision,
        "Invalid executable activation revision"
    );
    Ok(parsed)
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
            let activation_revision =
                confirm_active_release(expected, &resolution)?;
            let binding =
                resolution.release.and_then(|release| release.binding);
            match binding {
                Some(Binding::AlgorithmProposal(binding)) => {
                    ensure!(
                        binding.projection_version == 1 &&
                            valid_sha256(&binding.artifact_sha256) &&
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
                Some(Binding::Source(binding)) => {
                    ensure!(
                        valid_sha256(&binding.artifact_sha256) &&
                            valid_sha256(&binding.schema_sha256) &&
                            (1..=256)
                                .contains(&binding.schema_fullname.len()) &&
                            (1..=256).contains(&binding.schema_path.len()) &&
                            (1..=64).contains(&binding.parser.len()) &&
                            (1..=64).contains(&binding.source_kind.len()),
                        "Approved executable source binding unavailable"
                    );
                    Ok(ExecutableClass::ApprovedSource {
                        activation_revision,
                        binding: SourceReleaseContract {
                            schema_path: binding.schema_path,
                            parser: binding.parser,
                            source_kind: binding.source_kind,
                        },
                    })
                },
                _ => anyhow::bail!("Approved executable binding unavailable"),
            }
        },
        _ => anyhow::bail!("Executable capability unavailable"),
    }
}

fn valid_sha256(digest: &str) -> bool {
    digest.len() == 64 &&
        digest.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

#[cfg(test)]
mod tests {
    use galadril_registry::proto::{
        AlgorithmProposalBinding, ExecutableCapabilityRelease,
    };
    use serde_json::json;

    use super::*;

    #[test]
    fn executable_capabilities_discovery_checks_page_boundaries_and_withholds_disabled_rows()
    -> Result<()> {
        let mut available = AvailableExecutableVersions::new();
        let mut previous = None;
        let row = |id: &str, state: ExecutableCapabilityState| {
            ExecutableCapabilityResolution {
                capability_id: id.into(),
                capability_version: Some("1.0.0".into()),
                state: state.into(),
                release: None,
                activation_revision: None,
                ..ExecutableCapabilityResolution::default()
            }
        };
        let page = ListExecutableCapabilitiesResponse {
            capabilities: vec![
                row(
                    "signalprobe.algorithm.a",
                    ExecutableCapabilityState::Unmanaged,
                ),
                row(
                    "signalprobe.algorithm.b",
                    ExecutableCapabilityState::Inactive,
                ),
            ],
            next_page_token: Some("signalprobe.algorithm.b/1.0.0".into()),
        };
        let wrong_token = ListExecutableCapabilitiesResponse {
            next_page_token: Some("signalprobe.algorithm.a/1.0.0".into()),
            ..page.clone()
        };
        assert!(
            collect_available(&mut available, &mut previous, wrong_token)
                .is_err()
        );
        assert_eq!(
            collect_available(&mut available, &mut previous, page)?.as_deref(),
            Some("signalprobe.algorithm.b/1.0.0")
        );
        let repeated = ListExecutableCapabilitiesResponse {
            capabilities: vec![row(
                "signalprobe.algorithm.b",
                ExecutableCapabilityState::Unmanaged,
            )],
            next_page_token: None,
        };
        assert!(
            collect_available(&mut available, &mut previous, repeated)
                .is_err()
        );

        let final_page = ListExecutableCapabilitiesResponse {
            capabilities: vec![
                row(
                    "signalprobe.algorithm.c",
                    ExecutableCapabilityState::Revoked,
                ),
                ExecutableCapabilityResolution {
                    state: ExecutableCapabilityState::Active.into(),
                    activation_revision: Some(
                        "11111111-1111-4111-8111-111111111111".into(),
                    ),
                    release: Some(ExecutableCapabilityRelease {
                        capability_id: "signalprobe.algorithm.d".into(),
                        capability_version: "1.0.0".into(),
                        binding: Some(Binding::AlgorithmProposal(
                            AlgorithmProposalBinding {
                                artifact_sha256: "a".repeat(64),
                                projection_version: 1,
                                input_path: "data".into(),
                                output_key: "count".into(),
                            },
                        )),
                    }),
                    ..row(
                        "signalprobe.algorithm.d",
                        ExecutableCapabilityState::Inactive,
                    )
                },
            ],
            next_page_token: None,
        };
        assert_eq!(
            collect_available(&mut available, &mut previous, final_page)?,
            None
        );
        assert_eq!(available.len(), 2);
        assert!(available.contains_key("signalprobe.algorithm.d"));
        assert!(
            available
                .get("signalprobe.algorithm.a")
                .is_some_and(
                    |versions| versions.contains(&Some("1.0.0".into()))
                )
        );
        Ok(())
    }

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
            ..ExecutableCapabilityResolution::default()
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
            ..ExecutableCapabilityResolution::default()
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

    #[test]
    fn verifies_active_source_from_exact_registry_release() -> Result<()> {
        let expected = ExecutableCapability {
            id: "fixture.input.signal",
            version: Some("1.0.0"),
        };
        let resolution = ExecutableCapabilityResolution {
            capability_id: expected.id.into(),
            capability_version: expected.version.map(str::to_owned),
            state: ExecutableCapabilityState::Active.into(),
            activation_revision: Some(
                "11111111-1111-4111-8111-111111111111".into(),
            ),
            release: Some(ExecutableCapabilityRelease {
                capability_id: expected.id.into(),
                capability_version: "1.0.0".into(),
                binding: Some(Binding::Source(
                    galadril_registry::proto::SourceReleaseBinding {
                        artifact_sha256: "a".repeat(64),
                        schema_path: "plugin/signal.avsc".into(),
                        parser: "json".into(),
                        source_kind: "signal".into(),
                        schema_fullname: "fixture.Signal".into(),
                        schema_sha256: "b".repeat(64),
                    },
                )),
            }),
            ..ExecutableCapabilityResolution::default()
        };
        let first = classify_resolution(expected, resolution.clone())?;
        let second = classify_resolution(
            expected,
            ExecutableCapabilityResolution {
                activation_revision: Some(
                    "22222222-2222-4222-8222-222222222222".into(),
                ),
                ..resolution
            },
        )?;
        assert_ne!(first, second);
        Ok(())
    }
}
