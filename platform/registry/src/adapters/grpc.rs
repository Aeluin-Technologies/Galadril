//! Typed gRPC boundary for Registry callers and the service binary.

mod acquisition;
mod models;

use std::collections::BTreeSet;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use secrecy::zeroize::Zeroizing;
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use tonic::metadata::{Ascii, MetadataValue};
use tonic::transport::{Channel, Endpoint};
use tonic::{Code, Request, Response, Status};

use crate::application::analytics::{MAX_DEFINITION_BYTES, SaveArtifact};
use crate::application::capabilities::{
    ActivationConflict, ActivationTransition, Replacement,
    SetCapabilityActivation,
};
use crate::application::gol::{
    GolCompileApproval, GolDependency, GolSummary, GolWorkspace,
    SaveGolOntology,
};
use crate::application::ports::revision::RevisionStore;
use crate::application::registry::{
    EmbeddingSelection, PipelineView, PutPipeline, Registry, TenantView,
};
use crate::domain::acquisition::SourceError;
use crate::domain::activation::{
    CapabilityResolution, CapabilityState, PipelineReleaseRetired,
};
use crate::domain::capabilities::{ExecutableBinding, ReleaseKind};
use crate::domain::embedding::{EmbeddingCatalog, EmbeddingProfile};
use crate::domain::gol::{GolDiagnostic, GolFile};
use crate::domain::state::{AnalyticRecord, GolBindingRecord};
use crate::proto;

/// GetGolBinding protocol negotiation. A v2 response must never reach an
/// older Gateway that silently discards unknown protobuf fields.
pub const PROJECTION_PROTOCOL: &str = "x-galadril-projection-version";

fn accepts_typed_binding(
    request: &Request<proto::GetGolBindingRequest>,
) -> bool {
    let mut versions = request.metadata().get_all(PROJECTION_PROTOCOL).iter();
    versions.next().and_then(|v| v.to_str().ok()) == Some("2") &&
        versions.next().is_none()
}

/// Cloneable generated client used by trusted internal services.
pub type RegistryClient = proto::registry_client::RegistryClient<
    tonic::service::interceptor::InterceptedService<
        Channel,
        GatewayCredential,
    >,
>;

/// Adds an operator-provisioned credential without trusting forwarded actor
/// headers.
#[derive(Clone, Default)]
pub struct GatewayCredential(Option<MetadataValue<Ascii>>);

impl tonic::service::Interceptor for GatewayCredential {
    fn call(
        &mut self,
        mut request: Request<()>,
    ) -> std::result::Result<Request<()>, Status> {
        if let Some(value) = &self.0 {
            request
                .metadata_mut()
                .insert("x-galadril-registry-key", value.clone());
        }
        Ok(request)
    }
}

impl GatewayCredential {
    fn from_key(key: &[u8]) -> Result<Self> {
        let mut value: MetadataValue<Ascii> =
            encode_gateway_key(key)?.parse()?;
        value.set_sensitive(true);
        Ok(Self(Some(value)))
    }
}

fn encode_gateway_key(key: &[u8]) -> Result<Zeroizing<String>> {
    use std::fmt::Write;
    ensure!(
        key.len() == 32,
        "Registry Gateway credential must contain 32 bytes"
    );
    let mut value = Zeroizing::new(String::with_capacity(64));
    for byte in key {
        write!(&mut value, "{byte:02x}")?;
    }
    Ok(value)
}

impl RegistryClient {
    /// Resolves live tenant profiles and verifies all fingerprints on receipt.
    ///
    /// # Errors
    ///
    /// Rejects invalid identities, RPC failure, a crossed tenant, invalid
    /// encoders, oversized selections and duplicate space identities.
    pub async fn embedding_profiles(
        &self,
        tenant: &str,
    ) -> Result<Vec<EmbeddingProfile>> {
        Ok(self.embedding_selection(tenant).await?.profiles)
    }

    /// Return operator-file approvals only if Registry attests their origin.
    /// Older servers and versioned model profiles grant no legacy access.
    ///
    /// # Errors
    /// Rejects invalid identities, unavailable Registry or invalid profiles.
    pub async fn legacy_embedding_profiles(
        &self,
        tenant: &str,
    ) -> Result<Vec<EmbeddingProfile>> {
        let selection = self.embedding_selection(tenant).await?;
        if selection.operator_catalog {
            return Ok(selection.profiles);
        }
        Ok(Vec::new())
    }

    async fn embedding_selection(
        &self,
        tenant: &str,
    ) -> Result<EmbeddingSelection> {
        ensure!(
            crate::domain::identity::valid_tenant(tenant),
            "Invalid embedding tenant"
        );
        let response = self
            .clone()
            .list_embedding_profiles(proto::ListEmbeddingProfilesRequest {
                tenant_id: tenant.to_owned(),
            })
            .await
            .context("Registry embedding profiles unavailable")?
            .into_inner();
        ensure!(response.tenant_id == tenant, "Unexpected profile tenant");
        let profiles = response
            .profiles_json
            .into_iter()
            .map(|bytes| serde_json::from_slice::<EmbeddingProfile>(&bytes))
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| {
                anyhow::anyhow!("Invalid Registry profile response")
            })?;
        EmbeddingCatalog::validate_selection(&profiles)?;
        Ok(EmbeddingSelection {
            profiles,
            operator_catalog: response.operator_catalog,
        })
    }

    /// Discovers initialized tenants without accepting event-supplied
    /// identities.
    ///
    /// # Errors
    ///
    /// Returns an error if a discovery RPC fails or any page contains too
    /// many entries, an invalid tenant ID, or a malformed or repeated cursor.
    pub async fn discover_tenants(&mut self) -> Result<Vec<String>> {
        let mut tenants = BTreeSet::new();
        let mut cursors = BTreeSet::new();
        let mut page_token = None;
        loop {
            let page = self
                .list_tenants(proto::ListTenantsRequest {
                    limit: 100,
                    page_token,
                })
                .await
                .context("Registry tenant discovery failed")?
                .into_inner();
            ensure!(
                page.tenant_ids.len() <= 100,
                "Registry tenant discovery page exceeds limit"
            );
            for tenant in page.tenant_ids {
                ensure!(
                    crate::domain::identity::valid_tenant(&tenant),
                    "Registry returned invalid tenant identity"
                );
                tenants.insert(tenant);
            }
            let Some(next) = page.next_page_token else {
                return Ok(tenants.into_iter().collect());
            };
            crate::application::ports::revision::validate_discovery_page(
                100,
                Some(&next),
            )?;
            ensure!(
                cursors.insert(next.clone()),
                "Registry tenant discovery cursor repeated"
            );
            page_token = Some(next);
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
/// Internal endpoint and optional Gateway-only channel credential.
pub struct RegistryClientConfig {
    /// Registry gRPC endpoint; storage coordinates are intentionally absent.
    pub endpoint: String,
    /// Operator-owned Gateway credential; workload-only clients omit it.
    #[serde(default)]
    pub gateway_key_file: Option<std::path::PathBuf>,
}

impl RegistryClientConfig {
    /// Creates a typed Registry client from the validated endpoint.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid endpoint or a configured credential
    /// that cannot be read from its approved mount or encoded for gRPC.
    ///
    /// # Panics
    ///
    /// Panics if channel setup runs outside a Tokio runtime.
    pub fn connect_lazy(&self) -> Result<RegistryClient> {
        self.channel(std::time::Duration::from_secs(30))
    }

    /// Build a separate channel for profile writes that may import weights.
    /// All other operations retain the ordinary 30-second budget.
    ///
    /// # Errors
    /// Rejects invalid endpoints and unreadable or malformed Gateway keys.
    ///
    /// # Panics
    /// Panics if channel setup runs outside a Tokio runtime.
    pub fn model_writer(&self) -> Result<RegistryClient> {
        self.channel(std::time::Duration::from_secs(900))
    }

    fn channel(&self, timeout: std::time::Duration) -> Result<RegistryClient> {
        let path = self.gateway_key_file.clone().or_else(|| {
            std::env::var_os("REGISTRY_GATEWAY_KEY_PATH")
                .map(std::path::PathBuf::from)
        });
        let credential = if let Some(path) = path {
            let key = Zeroizing::new(
                crate::adapters::deployment_file::DeploymentFile::RegistryKey
                    .read_key(&path)?,
            );
            GatewayCredential::from_key(key.as_slice())?
        } else {
            GatewayCredential::default()
        };
        registry_channel(&self.endpoint, credential, timeout)
    }
}

/// Creates a bounded lazy channel without issuing network I/O at startup.
///
/// # Errors
///
/// Returns an error if the endpoint cannot be parsed by Tonic.
///
/// # Panics
///
/// Panics if channel setup runs outside a Tokio runtime.
pub fn registry_client(endpoint: &str) -> Result<RegistryClient> {
    registry_channel(
        endpoint,
        GatewayCredential::default(),
        std::time::Duration::from_secs(30),
    )
}

/// Creates a Gateway-authenticated client; pipeline workloads use
/// `registry_client`.
///
/// # Errors
///
/// Returns an error for an invalid endpoint or credential. The key must
/// contain exactly 32 bytes and be encodable as ASCII request metadata.
///
/// # Panics
///
/// Panics if channel setup runs outside a Tokio runtime.
pub fn registry_client_with_key(
    endpoint: &str,
    key: &[u8],
) -> Result<RegistryClient> {
    registry_channel(
        endpoint,
        GatewayCredential::from_key(key)?,
        std::time::Duration::from_secs(30),
    )
}

fn registry_channel(
    endpoint: &str,
    credential: GatewayCredential,
    timeout: std::time::Duration,
) -> Result<RegistryClient> {
    let endpoint = Endpoint::from_shared(endpoint.to_owned())?
        .connect_timeout(std::time::Duration::from_secs(5))
        .timeout(timeout);
    Ok(proto::registry_client::RegistryClient::with_interceptor(
        endpoint.connect_lazy(),
        credential,
    ))
}

/// gRPC implementation delegating every mutation to canonical domain
/// semantics.
pub struct RegistryGrpc<S> {
    registry: Arc<Registry<S>>,
    gateway_key: Option<[u8; 32]>,
}

impl<S> RegistryGrpc<S> {
    /// Shares one Registry domain instance across concurrent gRPC requests.
    pub fn new(registry: Arc<Registry<S>>) -> Self {
        Self {
            registry,
            gateway_key: None,
        }
    }

    /// Enables source RPCs only for the dedicated Gateway channel credential.
    ///
    /// # Errors
    ///
    /// Returns an error if the credential does not contain exactly 32 bytes
    /// or cannot be encoded for hashing.
    pub fn with_gateway_key(mut self, key: &[u8]) -> Result<Self> {
        self.gateway_key =
            Some(Sha256::digest(encode_gateway_key(key)?.as_bytes()).into());
        Ok(self)
    }

    fn checked_gateway_request<T>(
        &self,
        request: Request<T>,
    ) -> Result<T, Status> {
        let denied =
            || Status::permission_denied("Gateway source channel required");
        let expected = self.gateway_key.as_ref().ok_or_else(denied)?;
        let mut values =
            request.metadata().get_all("x-galadril-registry-key").iter();
        let value = values
            .next()
            .and_then(|value| value.to_str().ok())
            .filter(|value| value.len() == 64)
            .ok_or_else(denied)?;
        if values.next().is_some() {
            return Err(denied());
        }
        let digest = Sha256::digest(value.as_bytes());
        if !bool::from(expected.as_slice().ct_eq(digest.as_slice())) {
            return Err(denied());
        }
        Ok(request.into_inner())
    }
}

#[tonic::async_trait]
impl<S> proto::registry_server::Registry for RegistryGrpc<S>
where
    S: RevisionStore + 'static,
{
    async fn list_tenants(
        &self,
        request: Request<proto::ListTenantsRequest>,
    ) -> Result<Response<proto::ListTenantsResponse>, Status> {
        let request = request.into_inner();
        let page = self
            .registry
            .list_tenants(
                if request.limit == 0 {
                    100
                } else {
                    request.limit
                },
                request.page_token.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::ListTenantsResponse {
            tenant_ids: page.tenant_ids,
            next_page_token: page.next_page_token,
        }))
    }

    async fn validate_tenants(
        &self,
        request: Request<proto::ValidateTenantsRequest>,
    ) -> Result<Response<proto::ValidateTenantsResponse>, Status> {
        let request = request.into_inner();
        let existence = self
            .registry
            .validate_tenants(&request.tenant_ids)
            .await
            .map_err(domain_status)?;
        let tenants = request
            .tenant_ids
            .into_iter()
            .zip(existence)
            .map(|(tenant_id, exists)| proto::TenantValidation {
                tenant_id,
                exists,
            })
            .collect();
        Ok(Response::new(proto::ValidateTenantsResponse { tenants }))
    }

    async fn get_tenant(
        &self,
        request: Request<proto::GetTenantRequest>,
    ) -> Result<Response<proto::Tenant>, Status> {
        let request = request.into_inner();
        let tenant = self
            .registry
            .tenant(&request.tenant_id)
            .await
            .map_err(domain_status)?;
        Ok(Response::new(tenant_message(tenant)))
    }

    async fn put_tenant(
        &self,
        request: Request<proto::PutTenantRequest>,
    ) -> Result<Response<proto::Tenant>, Status> {
        let request = request.into_inner();
        let tenant = self
            .registry
            .put_tenant(&request.tenant_id)
            .await
            .map_err(domain_status)?;
        Ok(Response::new(tenant_message(tenant)))
    }

    async fn delete_tenant(
        &self,
        request: Request<proto::DeleteTenantRequest>,
    ) -> Result<Response<proto::DeleteTenantResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        self.registry
            .delete_tenant(&request.tenant_id, &request.confirmation_tenant_id)
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::DeleteTenantResponse {}))
    }

    async fn put_analytic_artifact(
        &self,
        request: Request<proto::PutAnalyticArtifactRequest>,
    ) -> Result<Response<proto::AnalyticArtifact>, Status> {
        let request = self.checked_gateway_request(request)?;
        if request.definition_json.len() > MAX_DEFINITION_BYTES {
            return Err(Status::invalid_argument(
                "Analytic definition too large",
            ));
        }
        let definition = serde_json::from_slice(&request.definition_json)
            .map_err(|_| {
                Status::invalid_argument("Invalid analytic definition")
            })?;
        let record = self
            .registry
            .save_artifact(SaveArtifact {
                tenant: &request.tenant_id,
                actor: &request.actor_id,
                id: &request.artifact_id,
                definition,
                shared: request.shared,
                expected: request.expected_revision_id.as_deref(),
            })
            .await
            .map_err(domain_status)?;
        Ok(Response::new(analytic_message(record)?))
    }

    async fn get_analytic_artifact(
        &self,
        request: Request<proto::GetAnalyticArtifactRequest>,
    ) -> Result<Response<proto::AnalyticArtifact>, Status> {
        let request = self.checked_gateway_request(request)?;
        let record = self
            .registry
            .artifact(
                &request.tenant_id,
                &request.actor_id,
                &request.artifact_id,
                request.revision_id.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(analytic_message(record)?))
    }

    async fn list_analytic_artifacts(
        &self,
        request: Request<proto::ListAnalyticArtifactsRequest>,
    ) -> Result<Response<proto::ListAnalyticArtifactsResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let page = self
            .registry
            .artifact_page(
                &request.tenant_id,
                &request.actor_id,
                request.limit,
                request.after_id.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::ListAnalyticArtifactsResponse {
            artifacts: page
                .artifacts
                .into_iter()
                .map(analytic_message)
                .collect::<Result<Vec<_>, _>>()?,
            next_after_id: page.next,
        }))
    }

    async fn put_pipeline(
        &self,
        request: Request<proto::PutPipelineRequest>,
    ) -> Result<Response<proto::Pipeline>, Status> {
        let request = request.into_inner();
        let definition = json_from_bytes(&request.definition_json)?;
        let input = PutPipeline {
            tenant_id: &request.tenant_id,
            pipeline_id: &request.pipeline_id,
            name: &request.name,
            owner_id: &request.owner_id,
            definition,
            author: &request.author_id,
            message: &request.message,
            expected_revision_id: request.expected_revision_id.as_deref(),
            create_only: request.create_only,
        };
        let view = if let Some(command) = request.authoring_command_json {
            let command = serde_json::from_slice(&command).map_err(|_| {
                Status::invalid_argument("invalid authoring command")
            })?;
            self.registry.author_pipeline(input, command).await
        } else {
            self.registry.put_pipeline(input).await
        }
        .map_err(domain_status)?;
        Ok(Response::new(pipeline_message(view)?))
    }

    async fn get_pipeline(
        &self,
        request: Request<proto::GetPipelineRequest>,
    ) -> Result<Response<proto::Pipeline>, Status> {
        let request = request.into_inner();
        let view = if let Some(revision) = request.revision_id.as_deref() {
            self.registry
                .pipeline_revision(
                    &request.tenant_id,
                    &request.pipeline_id,
                    revision,
                )
                .await
                .map_err(domain_status)?
        } else {
            self.registry
                .current_pipeline(&request.tenant_id, &request.pipeline_id)
                .await
                .map_err(domain_status)?
        };
        Ok(Response::new(pipeline_message(view)?))
    }

    async fn list_pipelines(
        &self,
        request: Request<proto::ListPipelinesRequest>,
    ) -> Result<Response<proto::ListPipelinesResponse>, Status> {
        let request = request.into_inner();
        let pipelines = self
            .registry
            .list_pipelines(&request.tenant_id, request.limit as usize)
            .await
            .map_err(domain_status)?
            .into_iter()
            .map(pipeline_message)
            .collect::<Result<Vec<_>, _>>()?;
        Ok(Response::new(proto::ListPipelinesResponse { pipelines }))
    }

    async fn publish_pipeline(
        &self,
        request: Request<proto::PublishPipelineRequest>,
    ) -> Result<Response<proto::Pipeline>, Status> {
        let request = request.into_inner();
        let pipeline = self
            .registry
            .publish_pipeline(
                &request.tenant_id,
                &request.pipeline_id,
                &request.revision_id,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(pipeline_message(pipeline)?))
    }

    async fn delete_pipeline(
        &self,
        request: Request<proto::DeletePipelineRequest>,
    ) -> Result<Response<proto::DeletePipelineResponse>, Status> {
        let request = request.into_inner();
        let revision_id = self
            .registry
            .delete_pipeline(
                &request.tenant_id,
                &request.pipeline_id,
                &request.expected_revision_id,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::DeletePipelineResponse { revision_id }))
    }

    async fn list_published_pipelines(
        &self,
        request: Request<proto::ListPublishedPipelinesRequest>,
    ) -> Result<Response<proto::ListPipelinesResponse>, Status> {
        let request = request.into_inner();
        let pipelines = self
            .registry
            .list_published_pipelines(
                &request.tenant_id,
                request.limit as usize,
            )
            .await
            .map_err(domain_status)?
            .into_iter()
            .map(pipeline_message)
            .collect::<Result<Vec<_>, _>>()?;
        Ok(Response::new(proto::ListPipelinesResponse { pipelines }))
    }

    async fn get_runtime_pipeline(
        &self,
        request: Request<proto::GetRuntimePipelineRequest>,
    ) -> Result<Response<proto::Pipeline>, Status> {
        let request = request.into_inner();
        let record = self
            .registry
            .runtime_pipeline(
                &request.tenant_id,
                &request.pipeline_id,
                &request.revision_id,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(pipeline_message(PipelineView {
            head_revision_id: request.revision_id,
            record,
        })?))
    }

    async fn get_sources(
        &self,
        request: Request<proto::GetSourcesRequest>,
    ) -> Result<Response<proto::SourcesResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let sources = self
            .registry
            .sources(&request.tenant_id)
            .await
            .map_err(domain_status)?;
        acquisition::reply(&sources)
    }

    async fn change_source(
        &self,
        request: Request<proto::ChangeSourceRequest>,
    ) -> Result<Response<proto::SourcesResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        if request.change_json.len() > 8192 {
            return Err(Status::invalid_argument("Oversized source command"));
        }
        let change = serde_json::from_slice(&request.change_json)
            .map_err(|_| Status::invalid_argument("Invalid source command"))?;
        let sources = self
            .registry
            .change_source(
                &request.tenant_id,
                &request.author,
                &request.expected_revision,
                change,
            )
            .await
            .map_err(domain_status)?;
        acquisition::reply(&sources)
    }

    async fn get_model_profile(
        &self,
        request: Request<proto::GetModelProfileRequest>,
    ) -> Result<Response<proto::ModelProfileView>, Status> {
        self.read_models(self.checked_gateway_request(request)?)
            .await
    }

    async fn put_model_profile(
        &self,
        request: Request<proto::PutModelProfileRequest>,
    ) -> Result<Response<proto::ModelProfileView>, Status> {
        self.save_models(self.checked_gateway_request(request)?)
            .await
    }

    async fn resolve_model(
        &self,
        request: Request<proto::ResolveModelRequest>,
    ) -> Result<Response<proto::ModelResolution>, Status> {
        self.resolve_plan(self.checked_gateway_request(request)?)
            .await
    }

    async fn list_embedding_profiles(
        &self,
        request: Request<proto::ListEmbeddingProfilesRequest>,
    ) -> Result<Response<proto::ListEmbeddingProfilesResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let selection = self
            .registry
            .embedding_profiles(&request.tenant_id)
            .await
            .map_err(domain_status)?;
        let profiles_json = selection
            .profiles
            .iter()
            .map(serde_json::to_vec)
            .collect::<Result<Vec<_>, _>>()
            .map_err(|_| {
                Status::internal("Embedding profile encoding failed")
            })?;
        Ok(Response::new(proto::ListEmbeddingProfilesResponse {
            tenant_id: request.tenant_id,
            profiles_json,
            operator_catalog: selection.operator_catalog,
        }))
    }

    async fn list_executable_capabilities(
        &self,
        request: Request<proto::ListExecutableCapabilitiesRequest>,
    ) -> Result<Response<proto::ListExecutableCapabilitiesResponse>, Status>
    {
        let request = self.checked_gateway_request(request)?;
        let page = self
            .registry
            .list_executable_capabilities(
                &request.tenant_id,
                if request.limit == 0 {
                    100
                } else {
                    request.limit
                },
                request.page_token.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::ListExecutableCapabilitiesResponse {
            pending_archives: page
                .pending_archives
                .into_iter()
                .map(|receipt| proto::PluginArchiveReceipt {
                    plugin_id: receipt.plugin_id,
                    version: receipt.version,
                    sha256: receipt.sha256,
                    files: Vec::new(),
                })
                .collect(),
            capabilities: page
                .capabilities
                .into_iter()
                .map(capability_message)
                .collect::<Result<Vec<_>, _>>()?,
            next_page_token: page.next_page_token,
        }))
    }

    async fn resolve_executable_capability(
        &self,
        request: Request<proto::ResolveExecutableCapabilityRequest>,
    ) -> Result<Response<proto::ExecutableCapabilityResolution>, Status> {
        let request = self.checked_gateway_request(request)?;
        let decision = self
            .registry
            .resolve_executable_capability(
                &request.tenant_id,
                &request.capability_id,
                request.capability_version.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(capability_message(decision)?))
    }

    async fn set_executable_capability_activation(
        &self,
        request: Request<proto::SetExecutableCapabilityActivationRequest>,
    ) -> Result<Response<proto::ExecutableCapabilityResolution>, Status> {
        let request = self.checked_gateway_request(request)?;
        let transition = match proto::ExecutableCapabilityState::try_from(
            request.desired_state,
        ) {
            Ok(proto::ExecutableCapabilityState::Active) => {
                ActivationTransition::Activate
            },
            Ok(proto::ExecutableCapabilityState::Revoked) => {
                ActivationTransition::Revoke
            },
            Ok(proto::ExecutableCapabilityState::Resume) => {
                ActivationTransition::Resume
            },
            _ => {
                return Err(Status::invalid_argument(
                    "Invalid executable capability transition",
                ));
            },
        };
        let revision = |value: &str| {
            uuid::Uuid::parse_str(value)
                .ok()
                .filter(|revision| revision.to_string() == value)
                .ok_or_else(|| {
                    Status::invalid_argument("Invalid activation revision")
                })
        };
        let expected_revision = request
            .expected_activation_revision
            .as_deref()
            .map(revision)
            .transpose()?;
        let replacement = match (
            request.replaces_version.as_deref(),
            request.replaces_revision.as_deref(),
        ) {
            (None, None) => None,
            (Some(version), Some(value)) => Some(Replacement {
                version,
                revision: revision(value)?,
            }),
            _ => {
                return Err(Status::invalid_argument(
                    "Incomplete activation replacement",
                ));
            },
        };
        let decision = self
            .registry
            .set_executable_capability_activation(SetCapabilityActivation {
                tenant: &request.tenant_id,
                capability_id: &request.capability_id,
                version: &request.capability_version,
                transition,
                expected_revision,
                actor: &request.actor_id,
                installation_json: request.installation_json.as_deref(),
                expected_release_sha256: request
                    .expected_release_sha256
                    .as_deref(),
                replacement,
            })
            .await
            .map_err(domain_status)?;
        Ok(Response::new(capability_message(decision)?))
    }

    async fn import_plugin_archive(
        &self,
        request: Request<proto::ImportPluginArchiveRequest>,
    ) -> Result<Response<proto::PluginArchiveReceipt>, Status> {
        use crate::application::plugin_archives::ImportError;

        let request = self.checked_gateway_request(request)?;
        let receipt = self
            .registry
            .import_plugin_archive(
                &request.tenant_id,
                &request.actor_id,
                request.archive,
            )
            .await
            .map_err(|error| match error {
                ImportError::Invalid => {
                    Status::invalid_argument("Invalid plugin archive")
                },
                ImportError::Capacity => Status::resource_exhausted(
                    "Plugin quarantine capacity exceeded",
                ),
                ImportError::Unavailable => {
                    Status::unavailable("Plugin quarantine unavailable")
                },
            })?;
        Ok(Response::new(proto::PluginArchiveReceipt {
            plugin_id: receipt.plugin_id,
            version: receipt.version,
            sha256: receipt.sha256,
            files: receipt.files,
        }))
    }

    async fn save_gol_ontology(
        &self,
        request: Request<proto::SaveGolOntologyRequest>,
    ) -> Result<Response<proto::GolWorkspace>, Status> {
        let request = self.checked_gateway_request(request)?;
        let workspace = self
            .registry
            .save_gol_ontology(SaveGolOntology {
                tenant_id: &request.tenant_id,
                ontology_id: &request.ontology_id,
                display_name: &request.display_name,
                files: request
                    .files
                    .into_iter()
                    .map(|file| GolFile {
                        path: file.path,
                        text: file.text,
                    })
                    .collect(),
                author: &request.author,
                expected_revision: request.expected_revision.as_deref(),
                origin: request.origin.map(|origin| {
                    crate::domain::gol::GolPackageOrigin {
                        plugin_id: origin.plugin_id,
                        plugin_version: origin.plugin_version,
                        package_version: origin.package_version,
                    }
                }),
            })
            .await
            .map_err(domain_status)?;
        Ok(Response::new(workspace_message(workspace)))
    }

    async fn get_gol_workspace(
        &self,
        request: Request<proto::GetGolWorkspaceRequest>,
    ) -> Result<Response<proto::GolWorkspace>, Status> {
        let request = self.checked_gateway_request(request)?;
        let workspace = self
            .registry
            .gol_workspace(
                &request.tenant_id,
                &request.ontology_id,
                request.source_revision.as_deref(),
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(workspace_message(workspace)))
    }

    async fn preview_gol_dependencies(
        &self,
        request: Request<proto::PreviewGolDependenciesRequest>,
    ) -> Result<Response<proto::GolDependencyPreview>, Status> {
        let request = self.checked_gateway_request(request)?;
        let preview = self
            .registry
            .preview_gol_dependencies(
                &request.tenant_id,
                &request.ontology_id,
                &request.source_revision,
                &request.approved_owners,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::GolDependencyPreview {
            required_owners: preview.required_owners,
            plan_pin: preview.plan_pin,
            dependencies: preview
                .dependencies
                .into_iter()
                .map(dependency_message)
                .collect(),
        }))
    }

    async fn validate_gol_ontology(
        &self,
        request: Request<proto::ValidateGolOntologyRequest>,
    ) -> Result<Response<proto::GolValidation>, Status> {
        let request = self.checked_gateway_request(request)?;
        let result = self
            .registry
            .validate_gol_ontology(
                &request.tenant_id,
                &request.ontology_id,
                &request.source_revision,
                &GolCompileApproval {
                    plan_pin: request.plan_pin,
                    approved_owners: request.approved_owners,
                },
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::GolValidation {
            ontology_id: result.ontology_id,
            source_revision: result.source_revision,
            status: result.status,
            diagnostics: result
                .diagnostics
                .into_iter()
                .map(diagnostic_message)
                .collect(),
            dependencies: result
                .dependencies
                .into_iter()
                .map(dependency_message)
                .collect(),
        }))
    }

    async fn publish_gol_ontology(
        &self,
        request: Request<proto::PublishGolOntologyRequest>,
    ) -> Result<Response<proto::GolPublication>, Status> {
        let request = self.checked_gateway_request(request)?;
        let result = self
            .registry
            .publish_gol_ontology(
                &request.tenant_id,
                &request.ontology_id,
                &request.source_revision,
                request.expected_generation.as_deref(),
                &request.author_id,
                &GolCompileApproval {
                    plan_pin: request.plan_pin,
                    approved_owners: request.approved_owners,
                },
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::GolPublication {
            ontology_id: result.ontology_id,
            source_revision: result.source_revision,
            generation: result.generation,
        }))
    }

    async fn delete_gol_ontology(
        &self,
        request: Request<proto::DeleteGolOntologyRequest>,
    ) -> Result<Response<proto::DeleteGolOntologyResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let revision = self
            .registry
            .delete_gol_ontology(
                &request.tenant_id,
                &request.ontology_id,
                &request.expected_revision,
                &request.author,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::DeleteGolOntologyResponse { revision }))
    }

    async fn list_gol_ontologies(
        &self,
        request: Request<proto::ListGolOntologiesRequest>,
    ) -> Result<Response<proto::ListGolOntologiesResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let result = self
            .registry
            .list_gol_ontologies(
                &request.tenant_id,
                if request.limit == 0 {
                    100
                } else {
                    request.limit as usize
                },
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::ListGolOntologiesResponse {
            ontologies: result.into_iter().map(summary_message).collect(),
        }))
    }

    async fn put_binding(
        &self,
        request: Request<proto::PutBindingRequest>,
    ) -> Result<Response<proto::GolBinding>, Status> {
        let request = self.checked_gateway_request(request)?;
        let binding = request.binding.ok_or_else(|| {
            Status::invalid_argument("GOL binding is required")
        })?;
        if binding.resource_resolver.is_some() ||
            binding.projection_version.is_some() ||
            binding.projection_publication_sha256.is_some()
        {
            return Err(Status::invalid_argument(
                "Binding approvals are runtime projections",
            ));
        }
        let input = GolBindingRecord {
            pipeline_id: binding.pipeline_id,
            block_id: binding.block_id,
            ontology_id: binding.ontology_id,
            generation: String::new(),
            source_revision: String::new(),
            symbols: binding.symbols,
            updated_at_ms: 0,
        };
        let (binding, revision) = self
            .registry
            .put_binding(
                &request.tenant_id,
                &request.expected_revision_id,
                input,
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(binding_message(binding, &revision)))
    }

    async fn list_bindings(
        &self,
        request: Request<proto::ListBindingsRequest>,
    ) -> Result<Response<proto::ListBindingsResponse>, Status> {
        let request = self.checked_gateway_request(request)?;
        let bindings = self
            .registry
            .list_bindings(
                &request.tenant_id,
                request.pipeline_id.as_deref(),
                request.revision_id.as_deref(),
                if request.limit == 0 {
                    100
                } else {
                    request.limit as usize
                },
            )
            .await
            .map_err(domain_status)?;
        Ok(Response::new(proto::ListBindingsResponse {
            bindings: bindings
                .into_iter()
                .map(|binding| {
                    binding_message(
                        binding,
                        request.revision_id.as_deref().unwrap_or_default(),
                    )
                })
                .collect(),
        }))
    }

    async fn get_gol_binding(
        &self,
        request: Request<proto::GetGolBindingRequest>,
    ) -> Result<Response<proto::GolBinding>, Status> {
        let typed = accepts_typed_binding(&request);
        let request = self.checked_gateway_request(request)?;
        let runtime = self
            .registry
            .runtime_gol_binding(
                &request.tenant_id,
                &request.pipeline_id,
                &request.pipeline_revision_id,
                &request.block_id,
            )
            .await
            .map_err(domain_status)?;
        let mut response =
            binding_message(runtime.binding, &request.pipeline_revision_id);
        response.projection_version =
            Some(match runtime.projection_publication_sha256 {
                Some(digest) if typed => {
                    response.projection_publication_sha256 = Some(digest);
                    2
                },
                Some(_) => {
                    return Err(Status::failed_precondition(
                        "Typed GOL publication required",
                    ));
                },
                None => 1,
            });
        if let Some(resolver) = runtime.resource_resolver {
            response.resource_resolver =
                Some(proto::PublishedResourceResolver {
                    tenant_id: request.tenant_id,
                    pipeline_id: request.pipeline_id,
                    pipeline_revision_id: request.pipeline_revision_id,
                    block_id: request.block_id,
                    capability_id: resolver.selected.capability_id,
                    capability_version: resolver.selected.capability_version,
                    activation_revision: resolver
                        .activation_revision
                        .to_string(),
                    publication_sha256: resolver.publication_sha256,
                    release: Some(resource_resolver_message(resolver.release)),
                });
        }
        Ok(Response::new(response))
    }
}

fn analytic_message(
    record: AnalyticRecord,
) -> Result<proto::AnalyticArtifact, Status> {
    Ok(proto::AnalyticArtifact {
        artifact_id: record.artifact_id,
        owner_id: record.owner_id,
        shared: record.shared,
        definition_json: json_bytes(&record.definition)?,
        head_revision_id: record.revision,
        previous_revision_id: record.previous_revision,
        updated_at_ms: record.updated_at_ms,
    })
}

fn summary_message(summary: GolSummary) -> proto::GolSummary {
    proto::GolSummary {
        ontology_id: summary.ontology_id,
        display_name: summary.display_name,
        source_revision: summary.source_revision,
        active_generation: summary.active_generation,
        active_source_revision: summary.active_source_revision,
        status: summary.status,
        origin: summary.origin.map(|origin| proto::GolPackageOrigin {
            plugin_id: origin.plugin_id,
            plugin_version: origin.plugin_version,
            package_version: origin.package_version,
        }),
    }
}

fn diagnostic_message(item: GolDiagnostic) -> proto::GolDiagnostic {
    proto::GolDiagnostic {
        code: item.code,
        message: item.message,
        path: item.path,
        start: item.start as u64,
        end: item.end as u64,
        severity: item.severity,
    }
}

fn dependency_message(item: GolDependency) -> proto::GolDependency {
    proto::GolDependency {
        ontology_id: item.ontology_id,
        generation: item.generation,
        source_revision: item.source_revision,
    }
}

fn workspace_message(workspace: GolWorkspace) -> proto::GolWorkspace {
    proto::GolWorkspace {
        summary: Some(summary_message(workspace.summary)),
        files: workspace
            .files
            .into_iter()
            .map(|file| proto::GolFile {
                path: file.path,
                text: file.text,
            })
            .collect(),
        diagnostics: workspace
            .diagnostics
            .into_iter()
            .map(diagnostic_message)
            .collect(),
        dependencies: workspace
            .dependencies
            .into_iter()
            .map(dependency_message)
            .collect(),
    }
}

fn binding_message(
    binding: GolBindingRecord,
    revision: &str,
) -> proto::GolBinding {
    proto::GolBinding {
        pipeline_id: binding.pipeline_id,
        block_id: binding.block_id,
        ontology_id: binding.ontology_id,
        generation: binding.generation,
        source_revision: binding.source_revision,
        symbols: binding.symbols,
        updated_at_ms: binding.updated_at_ms,
        head_revision_id: revision.into(),
        resource_resolver: None,
        projection_version: None,
        projection_publication_sha256: None,
    }
}

fn tenant_message(view: TenantView) -> proto::Tenant {
    proto::Tenant {
        tenant_id: view.tenant_id,
        head_revision_id: view.head_revision_id,
    }
}

fn pipeline_message(view: PipelineView) -> Result<proto::Pipeline, Status> {
    Ok(proto::Pipeline {
        authoring_json: serde_json::to_vec(&view.record.authoring)
            .map_err(|_| Status::internal("authoring serialization failed"))?,
        previous_revision_id: view.record.previous_revision_id,
        pipeline_id: view.record.pipeline_id,
        name: view.record.name,
        owner_id: view.record.owner_id,
        head_revision_id: view.head_revision_id,
        published_revision_id: view.record.published_revision_id,
        definition_json: json_bytes(&view.record.definition)?,
        author_id: view.record.author_id,
        message: view.record.message,
        created_at_ms: view.record.created_at_ms,
        updated_at_ms: view.record.updated_at_ms,
        deleted_at_ms: view.record.deleted_at_ms,
    })
}

fn capability_message(
    resolution: CapabilityResolution<'_>,
) -> Result<proto::ExecutableCapabilityResolution, Status> {
    let state = match resolution.state {
        CapabilityState::Unmanaged => {
            proto::ExecutableCapabilityState::Unmanaged
        },
        CapabilityState::Inactive => {
            proto::ExecutableCapabilityState::Inactive
        },
        CapabilityState::Active => proto::ExecutableCapabilityState::Active,
        CapabilityState::Revoked => proto::ExecutableCapabilityState::Revoked,
        CapabilityState::Unapproved => {
            proto::ExecutableCapabilityState::Unapproved
        },
    };
    use proto::ExecutableCapabilityKind as Kind;
    let kind = match resolution.kind {
        Some(ReleaseKind::Algorithm) => Kind::AlgorithmProposal,
        Some(ReleaseKind::Source) => Kind::Source,
        Some(ReleaseKind::McpTool) => Kind::McpTool,
        Some(ReleaseKind::ResourceResolver) => Kind::ResourceResolver,
        None => Kind::Unspecified,
    };
    let release = resolution
        .binding
        .zip(resolution.version.as_ref())
        .map(|(binding, version)| {
            use proto::executable_capability_release::Binding;
            let binding = match binding {
                ExecutableBinding::Algorithm(binding) => {
                    Binding::AlgorithmProposal(
                        proto::AlgorithmProposalBinding {
                            artifact_sha256: binding.artifact_sha256.clone(),
                            projection_version: u32::from(
                                binding.projection_version,
                            ),
                            input_path: binding.input_path.clone(),
                            output_key: binding.output_key.clone(),
                        },
                    )
                },
                ExecutableBinding::Source(binding) => {
                    Binding::Source(proto::SourceReleaseBinding {
                        artifact_sha256: binding.artifact_sha256().to_owned(),
                        schema_path: binding.schema_path().to_owned(),
                        parser: binding.parser().to_owned(),
                        source_kind: binding.source_kind().to_owned(),
                        schema_fullname: binding
                            .source_schema()
                            .fullname()
                            .to_owned(),
                        schema_sha256: binding
                            .source_schema()
                            .sha256()
                            .to_owned(),
                    })
                },
                ExecutableBinding::McpTool(binding) => {
                    let tools = binding
                        .tools()
                        .iter()
                        .map(|tool| {
                            Ok(proto::McpToolContract {
                                name: tool.name().to_owned(),
                                description: tool.description().to_owned(),
                                input_schema_json: tool
                                    .input_schema_json()
                                    .map_err(internal_status)?,
                                output_schema_json: tool
                                    .output_schema_json()
                                    .map_err(internal_status)?,
                            })
                        })
                        .collect::<Result<Vec<_>, Status>>()?;
                    Binding::McpTool(proto::McpToolBinding {
                        artifact_sha256: binding.artifact_sha256().to_owned(),
                        workload_alias: binding.workload_alias().to_owned(),
                        audience: binding.audience().to_owned(),
                        required_scopes: binding.scopes().to_vec(),
                        tools,
                    })
                },
                ExecutableBinding::ResourceResolver(binding) => {
                    Binding::ResourceResolver(resource_resolver_message(
                        binding,
                    ))
                },
            };
            Ok::<_, Status>(proto::ExecutableCapabilityRelease {
                capability_id: resolution.capability_id.clone(),
                capability_version: version.clone(),
                binding: Some(binding),
                frontend_json: resolution.frontend_json.map(str::to_owned),
            })
        })
        .transpose()?;
    Ok(proto::ExecutableCapabilityResolution {
        capability_id: resolution.capability_id,
        capability_version: resolution.version,
        state: state.into(),
        kind: kind.into(),
        marketplace_json: resolution.marketplace_json.map(str::to_owned),
        release_sha256: resolution.release_sha256.map(str::to_owned),
        installation_json: resolution
            .installation
            .as_ref()
            .map(serde_json::to_string)
            .transpose()
            .map_err(internal_status)?,
        release,
        installation_id: resolution
            .identity
            .as_ref()
            .map(|identity| identity.id.to_string()),
        ontology_generation: resolution.ontology_generation,
        installation_version: resolution
            .identity
            .map(|identity| identity.version),
        activation_revision: resolution
            .revision
            .map(|revision| revision.to_string()),
    })
}

fn resource_resolver_message(
    binding: &crate::domain::resource_capability::ResourceResolverBinding,
) -> proto::ResourceResolverBinding {
    proto::ResourceResolverBinding {
        artifact_sha256: binding.artifact_sha256.clone(),
        workload_alias: binding.workload_alias.clone(),
        transfer_symbol: binding.transfer_symbol.clone(),
        projection_version: u32::from(binding.projection_version),
    }
}

fn json_from_bytes(payload: &[u8]) -> Result<Value, Status> {
    if payload.len() > 16 * 1024 * 1024 {
        return Err(Status::invalid_argument(
            "JSON payload exceeds safety limit",
        ));
    }
    serde_json::from_slice(payload).map_err(invalid_status)
}

fn json_bytes(value: &Value) -> Result<Vec<u8>, Status> {
    serde_json::to_vec(value).map_err(internal_status)
}

#[expect(
    clippy::needless_pass_by_value,
    reason = "Result::map_err consumes the source error at this transport boundary"
)]
fn domain_status(error: anyhow::Error) -> Status {
    if let Some(reason) = error.downcast_ref::<SourceError>() {
        let code = match reason {
            SourceError::Conflict => Code::Aborted,
            SourceError::Quota => Code::ResourceExhausted,
            SourceError::Transition => Code::FailedPrecondition,
            SourceError::Unknown => Code::NotFound,
        };
        return Status::new(code, reason.to_string());
    }
    if error.is::<PipelineReleaseRetired>() {
        return Status::failed_precondition(error.to_string());
    }
    if error.is::<ActivationConflict>() {
        return Status::aborted(error.to_string());
    }
    if error.is::<crate::application::gol::PublicationCycle>() {
        return Status::failed_precondition(error.to_string());
    }
    if let Some(remote) =
        error.downcast_ref::<galadril_ontology::archive::remote::RemoteError>()
    {
        use galadril_ontology::archive::remote::RemoteError;
        return match remote {
            RemoteError::Conflict => {
                Status::aborted("Registry publication changed")
            },
            RemoteError::Integrity => {
                Status::data_loss("Registry persisted state failed validation")
            },
            RemoteError::Missing => {
                Status::not_found("Registry artifact unavailable")
            },
            RemoteError::Capacity => Status::resource_exhausted(
                "Registry publication capacity exceeded",
            ),
            RemoteError::Expired | RemoteError::Retained => {
                Status::failed_precondition(
                    "Registry generation is unavailable",
                )
            },
            RemoteError::Configuration | RemoteError::UnsupportedStorage => {
                Status::failed_precondition(
                    "Registry artifact storage is incompatible",
                )
            },
            _ => Status::unavailable("Registry storage is unavailable"),
        };
    }
    if error.is::<reqwest::Error>() || error.is::<tonic::Status>() {
        tracing::error!(event.name = "registry.backend_transport_failed");
        return Status::unavailable("Registry storage is unavailable");
    }
    let message = error.to_string();
    if message.contains("integrity check failed") ||
        message.contains("invalid Registry state artifact")
    {
        tracing::error!("registry_persisted_state_integrity_failed");
        return Status::data_loss(
            "Registry persisted state failed validation",
        );
    }
    if message.contains("S3") ||
        message.contains("lakeFS") ||
        message.contains("://") ||
        message.contains("lock poisoned")
    {
        tracing::error!("registry_storage_operation_failed");
        return Status::unavailable("Registry storage is unavailable");
    }
    let code = if message.contains("changed") {
        Code::Aborted
    } else if message.contains("unavailable") || message.contains("missing") {
        Code::NotFound
    } else {
        Code::InvalidArgument
    };
    Status::new(code, message)
}

fn invalid_status(error: impl std::fmt::Display) -> Status {
    Status::invalid_argument(error.to_string())
}

fn internal_status(error: impl std::fmt::Display) -> Status {
    tracing::error!(error = %error, "registry_response_serialization_failed");
    Status::internal("Registry response serialization failed")
}

#[cfg(test)]
#[path = "../../tests/unit/grpc_status.rs"]
mod status_tests;
