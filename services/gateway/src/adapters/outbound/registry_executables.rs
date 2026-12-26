//! Resolves executable activation through the Gateway-authenticated Registry
//! client.

use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_registry::domain::frontend::FrontendDescriptor;
use galadril_registry::domain::marketplace::{
    InstallationValues, MarketplaceDescriptor,
};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::executable_capability_release::Binding;
use galadril_registry::proto::{
    ExecutableCapabilityResolution, ExecutableCapabilityState,
    ListExecutableCapabilitiesRequest, ListExecutableCapabilitiesResponse,
    ResolveExecutableCapabilityRequest,
};
use tokio::time::{Instant, timeout_at};
use uuid::{Uuid, Variant, Version};

use crate::application::ports::capability_activation::{
    CapabilityActivationRequest, CapabilityActivationState,
    valid_release_sha256,
};
use crate::application::usecases::executable_capabilities::{
    AlgorithmProposal, AvailableExecutableVersions, ExecutableCapability,
    ExecutableCapabilityAuthority, ExecutableClass, SourceReleaseContract,
};
use crate::application::usecases::extension_frontend::{
    FrontendRelease, MarketplaceRelease, MarketplaceState,
};

const DISCOVERY_PAGE_SIZE: u32 = 100;
const DISCOVERY_MAX_PAGES: usize = 8;
const DISCOVERY_TIMEOUT: Duration = Duration::from_secs(10);

async fn discover_releases(
    mut client: RegistryClient,
    tenant: &str,
    mut consume: impl FnMut(ExecutableCapabilityResolution) -> Result<()> + Send,
) -> Result<()> {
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
        page_token = consume_page(&mut previous, page, &mut consume)?;
        if page_token.is_none() {
            return Ok(());
        }
    }
    anyhow::bail!("Executable capability discovery exceeds page limit")
}

#[async_trait::async_trait]
impl ExecutableCapabilityAuthority for RegistryClient {
    async fn available_versions(
        &self,
        tenant: &str,
    ) -> Result<AvailableExecutableVersions> {
        let mut available = AvailableExecutableVersions::new();
        discover_releases(self.clone(), tenant, |row| {
            record_available(&mut available, row)
        })
        .await?;
        Ok(available)
    }

    async fn frontend_releases(
        &self,
        tenant: &str,
    ) -> Result<Vec<FrontendRelease>> {
        let mut releases = Vec::new();
        discover_releases(self.clone(), tenant, |row| {
            if let Some(release) = active_frontend(row)? {
                releases.push(release);
            }
            Ok(())
        })
        .await?;
        Ok(releases)
    }

    async fn marketplace_releases(
        &self,
        tenant: &str,
    ) -> Result<Vec<MarketplaceRelease>> {
        let mut releases = Vec::new();
        discover_releases(self.clone(), tenant, |row| {
            if let Some(release) = marketplace_release(row)? {
                releases.push(release);
            }
            Ok(())
        })
        .await?;
        Ok(releases)
    }

    async fn frontend_release(
        &self,
        tenant: &str,
        reference: ExecutableCapability<'_>,
    ) -> Result<Option<FrontendRelease>> {
        let mut client = self.clone();
        let response = timeout_at(
            Instant::now() + DISCOVERY_TIMEOUT,
            client.resolve_executable_capability(
                ResolveExecutableCapabilityRequest {
                    tenant_id: tenant.to_owned(),
                    capability_id: reference.id.to_owned(),
                    capability_version: reference.version.map(str::to_owned),
                },
            ),
        )
        .await
        .context("Frontend release resolution deadline exceeded")?
        .context("Frontend release resolution unavailable")?
        .into_inner();
        ensure!(
            release_key(&response) == (reference.id, reference.version),
            "Frontend release identity conflict"
        );
        active_frontend(response)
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

fn consume_page(
    previous: &mut Option<(String, Option<String>)>,
    page: ListExecutableCapabilitiesResponse,
    mut consume: impl FnMut(ExecutableCapabilityResolution) -> Result<()>,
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
        consume(row)?;
    }
    Ok(page.next_page_token)
}

fn record_available(
    available: &mut AvailableExecutableVersions,
    row: ExecutableCapabilityResolution,
) -> Result<()> {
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
        ExecutableCapabilityState::Unapproved => return Ok(()),
        ExecutableCapabilityState::Unspecified |
        ExecutableCapabilityState::Resume => {
            anyhow::bail!("Unclassified executable capability")
        },
    }
    available
        .entry(row.capability_id)
        .or_default()
        .insert(row.capability_version);
    Ok(())
}

pub(super) fn installation_identity(
    row: &ExecutableCapabilityResolution,
) -> Result<Option<(Uuid, String)>> {
    match (
        row.installation_id.as_deref(),
        row.installation_version.as_deref(),
    ) {
        (None, None) => Ok(None),
        (Some(id), Some(version)) => {
            let selection = CapabilityActivationRequest::new(
                &row.capability_id,
                version,
                CapabilityActivationState::Active,
                Some(id),
            )?;
            let parsed = selection
                .expected_activation_revision()
                .context("Missing installation identity")?;
            ensure!(
                parsed.get_variant() == Variant::RFC4122,
                "Invalid installation identity"
            );
            Ok(Some((parsed, version.to_owned())))
        },
        _ => anyhow::bail!("Incomplete installation identity"),
    }
}

fn active_frontend(
    row: ExecutableCapabilityResolution,
) -> Result<Option<FrontendRelease>> {
    if ExecutableCapabilityState::try_from(row.state)? !=
        ExecutableCapabilityState::Active
    {
        return Ok(None);
    }
    let revision = confirm_active_release(
        ExecutableCapability {
            id: &row.capability_id,
            version: row.capability_version.as_deref(),
        },
        &row,
    )?;
    let identity = installation_identity(&row)?;
    let release = row.release.context("Frontend release unavailable")?;
    let Some(frontend) = release.frontend_json else {
        return Ok(None);
    };
    let marketplace = row
        .marketplace_json
        .as_deref()
        .map(MarketplaceDescriptor::parse)
        .transpose()?;
    let installation = approved_installation(
        marketplace.as_ref(),
        MarketplaceState::Active,
        row.release_sha256.as_deref(),
        row.installation_json.as_deref(),
    )?;
    // A pre-upgrade Registry only knows a single activation namespace.
    let (installation_id, installation_version) = identity
        .unwrap_or_else(|| (revision, release.capability_version.clone()));
    Ok(Some(FrontendRelease {
        ontology_generation: row
            .ontology_generation
            .as_deref()
            .map(str::parse)
            .transpose()?,
        installation_id,
        installation_version,
        capability_id: release.capability_id,
        version: release.capability_version,
        revision,
        frontend: FrontendDescriptor::parse(&frontend)?,
        installation,
    }))
}

fn marketplace_release(
    row: ExecutableCapabilityResolution,
) -> Result<Option<MarketplaceRelease>> {
    let Some(document) = row.marketplace_json.as_deref() else {
        return Ok(None);
    };
    let version = row
        .capability_version
        .as_deref()
        .context("Marketplace release version unavailable")?;
    let validated = CapabilityActivationRequest::new(
        &row.capability_id,
        version,
        CapabilityActivationState::Active,
        row.activation_revision.as_deref(),
    )?;
    let revision = validated.expected_activation_revision();
    let state = match ExecutableCapabilityState::try_from(row.state)? {
        ExecutableCapabilityState::Inactive
            if row.release.is_none() && revision.is_none() =>
        {
            MarketplaceState::Available
        },
        ExecutableCapabilityState::Active => {
            confirm_active_release(
                ExecutableCapability {
                    id: &row.capability_id,
                    version: Some(version),
                },
                &row,
            )?;
            MarketplaceState::Active
        },
        ExecutableCapabilityState::Revoked
            if row.release.is_none() && revision.is_some() =>
        {
            MarketplaceState::Disabled
        },
        ExecutableCapabilityState::Unapproved if row.release.is_none() => {
            MarketplaceState::Unapproved
        },
        _ => anyhow::bail!("Invalid Marketplace release state"),
    };
    let marketplace = MarketplaceDescriptor::parse(document)?;
    let installation = approved_installation(
        Some(&marketplace),
        state,
        row.release_sha256.as_deref(),
        row.installation_json.as_deref(),
    )?;
    let identity = installation_identity(&row)?;
    ensure!(
        identity.is_none() ||
            matches!(
                state,
                MarketplaceState::Active | MarketplaceState::Disabled
            ),
        "Inactive release has installation coordinates"
    );
    let (installation_id, installation_version) = identity.unzip();
    Ok(Some(MarketplaceRelease {
        installation_id,
        installation_version,
        capability_id: row.capability_id,
        version: version.to_owned(),
        revision,
        release_sha256: row.release_sha256,
        state,
        marketplace,
        installation,
    }))
}

fn approved_installation(
    marketplace: Option<&MarketplaceDescriptor>,
    state: MarketplaceState,
    digest: Option<&str>,
    installation: Option<&str>,
) -> Result<Option<InstallationValues>> {
    ensure!(
        digest.is_none_or(valid_release_sha256),
        "Invalid Marketplace release digest"
    );
    let schema = marketplace.and_then(MarketplaceDescriptor::installation);
    if schema.is_some() {
        ensure!(digest.is_some(), "Installable release digest unavailable");
    }
    match (schema, state, installation) {
        (Some(schema), MarketplaceState::Active, parameters) => {
            let values = schema.validate_values(parameters.unwrap_or("{}"))?;
            Ok(Some(values))
        },
        (Some(schema), MarketplaceState::Disabled, Some(parameters)) => {
            Ok(Some(schema.validate_values(parameters)?))
        },
        (_, _, None) => Ok(None),
        _ => anyhow::bail!(
            "Installation values have no approved active or disabled release"
        ),
    }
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
                        valid_sha256(&binding.artifact_sha256) &&
                            galadril_registry::gol::projection::valid_algorithm_projection(
                                binding.projection_version,
                                &binding.input_path,
                                &binding.output_key,
                            ),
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

    fn collect_available(
        available: &mut AvailableExecutableVersions,
        previous: &mut Option<(String, Option<String>)>,
        page: ListExecutableCapabilitiesResponse,
    ) -> Result<Option<String>> {
        consume_page(previous, page, |row| record_available(available, row))
    }

    #[test]
    fn marketplace_discloses_only_approved_metadata_under_a_consistent_state()
    -> Result<()> {
        let descriptor = serde_json::json!({
            "name": "Probe",
            "description": "Review probe configuration",
            "publisher": "Fixture publisher",
            "origin": "community",
        })
        .to_string();
        let revision = "11111111-1111-4111-8111-111111111111";
        let row = || ExecutableCapabilityResolution {
            capability_id: "fixture.observe".into(),
            capability_version: Some("1.0".into()),
            state: ExecutableCapabilityState::Inactive.into(),
            marketplace_json: Some(descriptor.clone()),
            ..ExecutableCapabilityResolution::default()
        };
        let available = marketplace_release(row())?
            .context("Available marketplace approval missing")?;
        assert!(available.state == MarketplaceState::Available);
        assert!(available.revision.is_none());
        let disabled = marketplace_release(ExecutableCapabilityResolution {
            state: ExecutableCapabilityState::Revoked.into(),
            activation_revision: Some(revision.into()),
            ..row()
        })?
        .context("Disabled marketplace approval missing")?;
        assert!(disabled.state == MarketplaceState::Disabled);
        assert_eq!(disabled.revision, Some(Uuid::parse_str(revision)?));
        assert!(
            marketplace_release(ExecutableCapabilityResolution {
                marketplace_json: None,
                ..row()
            })?
            .is_none()
        );
        for state in [
            ExecutableCapabilityState::Revoked,
            ExecutableCapabilityState::Active,
            ExecutableCapabilityState::Unmanaged,
        ] {
            assert!(
                marketplace_release(ExecutableCapabilityResolution {
                    state: state.into(),
                    ..row()
                })
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn marketplace_discloses_installation_values_only_to_managers()
    -> Result<()> {
        let revision = "11111111-1111-4111-8111-111111111111";
        let digest = "a".repeat(64);
        let row = || {
            ExecutableCapabilityResolution {
            capability_id: "fixture.observe".into(),
            capability_version: Some("1.0".into()),
            state: ExecutableCapabilityState::Revoked.into(),
            activation_revision: Some(revision.into()),
            installation_id: Some("22222222-2222-4222-8222-222222222222".into()),
            installation_version: Some("0.9".into()),
            release_sha256: Some(digest.clone()),
            installation_json: Some(r#"{"batch":2}"#.into()),
            marketplace_json: Some(serde_json::json!({
                "name": "Probe",
                "description": "Review probe configuration",
                "publisher": "Fixture publisher",
                "origin": "community",
                "installation": {
                    "version": 1,
                    "inputs": [{"id":"batch","label":"Batch size","type":"integer","required":true,"min":1,"max":5}],
                    "dependencies": [],
                    "outputs": [],
                },
            }).to_string()),
            ..ExecutableCapabilityResolution::default()
        }
        };
        let admin = marketplace_release(row())?
            .context("Marketplace fixture missing")?
            .for_actor(true);
        let member = marketplace_release(row())?
            .context("Marketplace fixture missing")?
            .for_actor(false);
        let admin = serde_json::to_value(admin)?;
        let member = serde_json::to_value(member)?;
        assert_eq!(
            admin.get("parameters"),
            Some(&serde_json::json!({"batch":2}))
        );
        assert!(member.get("parameters").is_none());
        assert_eq!(
            member.get("installationId"),
            Some(&serde_json::json!("22222222-2222-4222-8222-222222222222"))
        );
        assert_eq!(
            member.get("installationVersion"),
            Some(&serde_json::json!("0.9"))
        );
        assert!(
            marketplace_release(ExecutableCapabilityResolution {
                installation_id: None,
                ..row()
            })
            .is_err()
        );
        assert_eq!(
            admin.get("releaseSha256"),
            Some(&serde_json::json!(digest))
        );
        assert!(
            marketplace_release(ExecutableCapabilityResolution {
                release_sha256: None,
                ..row()
            })
            .is_err()
        );
        assert!(
            marketplace_release(ExecutableCapabilityResolution {
                installation_json: Some(r#"{"batch":6}"#.into()),
                ..row()
            })
            .is_err()
        );
        Ok(())
    }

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
            pending_archives: Vec::new(),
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
            pending_archives: Vec::new(),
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
            pending_archives: Vec::new(),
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
                        frontend_json: None,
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
            release_sha256: None,
            installation_json: None,
            marketplace_json: None,
            capability_id: requested.id.into(),
            capability_version: requested.version.map(str::to_owned),
            state: ExecutableCapabilityState::Active.into(),
            activation_revision: Some(
                "11111111-1111-4111-8111-111111111111".into(),
            ),
            release: Some(ExecutableCapabilityRelease {
                frontend_json: None,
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
    fn typed_projection_requires_an_exact_live_approval() -> Result<()> {
        let requested = ExecutableCapability {
            id: "fixture.algorithm.review",
            version: Some("1.0.0"),
        };
        let approved = |version, path: &str| ExecutableCapabilityResolution {
            capability_id: requested.id.into(),
            capability_version: requested.version.map(str::to_owned),
            state: ExecutableCapabilityState::Active.into(),
            activation_revision: Some(
                "11111111-1111-4111-8111-111111111111".into(),
            ),
            release: Some(ExecutableCapabilityRelease {
                frontend_json: None,
                capability_id: requested.id.into(),
                capability_version: "1.0.0".into(),
                binding: Some(Binding::AlgorithmProposal(
                    AlgorithmProposalBinding {
                        artifact_sha256: "a".repeat(64),
                        projection_version: version,
                        input_path: path.into(),
                        output_key: "second".into(),
                    },
                )),
            }),
            ..ExecutableCapabilityResolution::default()
        };
        let path = "algorithm_results.first";
        let class = classify_resolution(requested, approved(2, path))?;
        let binding = json!({
            "artifact_sha256": "a".repeat(64), "projection_version": 2,
            "input_path": path, "output_key": "second"
        });
        class.verify_published_binding(Some(&binding))?;
        for (field, value) in [
            ("projection_version", json!(1)),
            ("input_path", json!("algorithm_results.other")),
            ("input_path", json!("data")),
            ("gol_projection_sha256", json!("f".repeat(64))),
        ] {
            let mut changed = binding.clone();
            changed
                .as_object_mut()
                .context("Expected binding")?
                .insert(field.into(), value);
            assert!(class.verify_published_binding(Some(&changed)).is_err());
        }
        for (version, input) in [
            (1, path),
            (3, path),
            (2, "algorithm_results.first.raw"),
            (2, "algorithm_results.second"),
        ] {
            assert!(
                classify_resolution(requested, approved(version, input))
                    .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn verifies_active_source_from_exact_registry_release() -> Result<()> {
        let expected = ExecutableCapability {
            id: "fixture.input.signal",
            version: Some("1.0.0"),
        };
        let resolution = ExecutableCapabilityResolution {
            release_sha256: None,
            installation_json: None,
            marketplace_json: None,
            capability_id: expected.id.into(),
            capability_version: expected.version.map(str::to_owned),
            state: ExecutableCapabilityState::Active.into(),
            activation_revision: Some(
                "11111111-1111-4111-8111-111111111111".into(),
            ),
            release: Some(ExecutableCapabilityRelease {
                frontend_json: None,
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
