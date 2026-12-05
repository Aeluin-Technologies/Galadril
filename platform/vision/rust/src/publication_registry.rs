//! Registry transport for the trusted Vision publication snapshot.

use std::collections::HashSet;
use std::time::Duration;

use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto;
use thiserror::Error;
use tonic::{Code, Request, Status};

use crate::publication::{
    Publication, PublicationCatalog, PublicationError, PublicationId,
    valid_segment,
};

const ATTEMPT_TIMEOUT: Duration = Duration::from_secs(10);
const PAGE_SIZE: u32 = 100;

/// Registry failures grouped by whether a publication poll can retry them.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum RegistryError {
    /// The tenant or publication does not exist yet, or Registry is
    /// unavailable.
    #[error("runtime publication is unavailable")]
    Pending,
    /// Registry rejected the service request.
    #[error("registry rejected runtime publication request")]
    Rejected,
    /// Registry returned inconsistent response coordinates or a malformed
    /// page.
    #[error("invalid registry publication response")]
    InvalidResponse,
    /// The requested or returned publication violates a Vision invariant.
    #[error(transparent)]
    Publication(#[from] PublicationError),
}

impl From<Status> for RegistryError {
    fn from(status: Status) -> Self {
        match status.code() {
            Code::NotFound | Code::Unavailable | Code::DeadlineExceeded => {
                Self::Pending
            },
            _ => Self::Rejected,
        }
    }
}

/// Loads compiled runtime definitions under Registry-controlled tenant scope.
pub struct RegistryPublications {
    client: RegistryClient,
}

impl RegistryPublications {
    /// Uses a Registry workload client already configured by trusted
    /// composition.
    pub fn new(client: RegistryClient) -> Self {
        Self { client }
    }

    /// Loads one explicitly pinned immutable publication.
    ///
    /// # Errors
    ///
    /// Reports an unavailable tenant or publication, a rejected request, or
    /// conflicting response coordinates or definition.
    pub async fn pinned(
        &self,
        identity: &PublicationId,
    ) -> Result<Publication, RegistryError> {
        self.validate_tenant(identity.tenant_id()).await?;

        let response = self
            .client
            .clone()
            .get_runtime_pipeline(bounded(proto::GetRuntimePipelineRequest {
                tenant_id: identity.tenant_id().to_owned(),
                pipeline_id: identity.pipeline_id().to_owned(),
                revision_id: identity.revision_id().to_owned(),
            }))
            .await?
            .into_inner();
        pinned_publication(identity, response)
    }

    /// Loads a consistent set of current tenant publications from Registry.
    ///
    /// Without an explicit tenant list, discovers tenants through Registry's
    /// cursor-paginated workload endpoint.
    ///
    /// # Errors
    ///
    /// Reports unavailable tenants or Registry, denied workload requests,
    /// invalid definitions, or ambiguous Registry responses.
    pub async fn snapshot(
        &self,
        tenants: Option<&[String]>,
    ) -> Result<PublicationCatalog, RegistryError> {
        let discovered;
        let tenants = match tenants {
            Some(tenants) => tenants,
            None => {
                discovered = self.discover_tenants().await?;
                &discovered
            },
        };

        let mut publications = Vec::new();
        for tenant_id in tenants {
            publications.extend(self.published(tenant_id).await?);
        }

        Ok(PublicationCatalog::new(publications)?)
    }

    /// Loads up to the Registry endpoint's limit of current tenant
    /// publications.
    ///
    /// # Errors
    ///
    /// Reports an unavailable tenant or Registry, a rejected request, or an
    /// invalid publication definition.
    pub async fn published(
        &self,
        tenant_id: &str,
    ) -> Result<Vec<Publication>, RegistryError> {
        self.validate_tenant(tenant_id).await?;

        let response = self
            .client
            .clone()
            .list_published_pipelines(bounded(
                proto::ListPublishedPipelinesRequest {
                    tenant_id: tenant_id.to_owned(),
                    limit: PAGE_SIZE,
                },
            ))
            .await?
            .into_inner();
        response
            .pipelines
            .into_iter()
            .map(|message| {
                let identity = PublicationId::new(
                    tenant_id,
                    &message.pipeline_id,
                    &message.head_revision_id,
                )?;
                Ok(Publication::from_runtime_definition(
                    identity,
                    &message.definition_json,
                )?)
            })
            .collect()
    }

    async fn validate_tenant(
        &self,
        tenant_id: &str,
    ) -> Result<(), RegistryError> {
        if !valid_segment(tenant_id, 1, 64) {
            return Err(PublicationError::InvalidIdentity.into());
        }

        let response = self
            .client
            .clone()
            .validate_tenants(bounded(proto::ValidateTenantsRequest {
                tenant_ids: vec![tenant_id.to_owned()],
            }))
            .await?
            .into_inner();
        match response.tenants.as_slice() {
            [tenant] if tenant.tenant_id == tenant_id && tenant.exists => {
                Ok(())
            },
            [tenant] if tenant.tenant_id == tenant_id => {
                Err(RegistryError::Pending)
            },
            _ => Err(RegistryError::InvalidResponse),
        }
    }

    async fn discover_tenants(&self) -> Result<Vec<String>, RegistryError> {
        let mut tenants = Vec::new();
        let mut observed = HashSet::new();
        let mut cursors = HashSet::new();
        let mut page_token = None;
        loop {
            let response = self
                .client
                .clone()
                .list_tenants(bounded(proto::ListTenantsRequest {
                    limit: PAGE_SIZE,
                    page_token,
                }))
                .await?
                .into_inner();
            for tenant in response.tenant_ids {
                if !valid_segment(&tenant, 1, 64) ||
                    !observed.insert(tenant.clone())
                {
                    return Err(RegistryError::InvalidResponse);
                }
                tenants.push(tenant);
            }

            let Some(cursor) = response.next_page_token else {
                return Ok(tenants);
            };
            if cursor.is_empty() || !cursors.insert(cursor.clone()) {
                return Err(RegistryError::InvalidResponse);
            }

            page_token = Some(cursor);
        }
    }
}

fn bounded<T>(message: T) -> Request<T> {
    let mut request = Request::new(message);
    request.set_timeout(ATTEMPT_TIMEOUT);
    request
}

fn pinned_publication(
    identity: &PublicationId,
    message: proto::Pipeline,
) -> Result<Publication, RegistryError> {
    if message.pipeline_id != identity.pipeline_id() ||
        message.head_revision_id != identity.revision_id()
    {
        return Err(RegistryError::InvalidResponse);
    }

    Ok(Publication::from_runtime_definition(
        identity.clone(),
        &message.definition_json,
    )?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pinned_response_must_match_pipeline_and_revision()
    -> Result<(), PublicationError> {
        let identity =
            PublicationId::new("tenant", "mail", "revision_2026-12-05_1200")?;
        for (pipeline, revision) in [
            ("foreign", identity.revision_id()),
            (identity.pipeline_id(), "other_revision_2026-12-05_1200"),
        ] {
            let message = proto::Pipeline {
                pipeline_id: pipeline.to_owned(),
                head_revision_id: revision.to_owned(),
                ..Default::default()
            };
            assert!(matches!(
                pinned_publication(&identity, message),
                Err(RegistryError::InvalidResponse)
            ));
        }
        Ok(())
    }

    #[test]
    fn only_transient_rpc_failures_are_reported_pending() {
        assert_eq!(
            RegistryError::from(Status::not_found("private")),
            RegistryError::Pending
        );
        assert_eq!(
            RegistryError::from(Status::deadline_exceeded("private")),
            RegistryError::Pending
        );
        assert_eq!(
            RegistryError::from(Status::permission_denied("private")),
            RegistryError::Rejected
        );
    }
}
