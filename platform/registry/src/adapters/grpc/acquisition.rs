//! Gateway-only source commands and typed replies.

use anyhow::Result;
use tonic::{Response, Status};

use super::{RegistryClient, internal_status};
use crate::domain::acquisition::{SourceChange, Sources};
use crate::proto::{ChangeSourceRequest, GetSourcesRequest, SourcesResponse};

pub(super) fn reply(
    sources: &Sources,
) -> Result<Response<SourcesResponse>, Status> {
    Ok(Response::new(SourcesResponse {
        sources_json: serde_json::to_vec(sources).map_err(internal_status)?,
    }))
}

fn decode(response: Response<SourcesResponse>) -> Result<Sources> {
    let sources: Sources =
        serde_json::from_slice(&response.into_inner().sources_json)?;
    sources.verify()?;
    Ok(sources)
}

impl RegistryClient {
    /// Read the authenticated tenant's source generations and revision.
    ///
    /// # Errors
    /// Fails for a denied, unavailable or invalid snapshot.
    pub async fn tenant_sources(&self, tenant: &str) -> Result<Sources> {
        decode(
            self.clone()
                .get_sources(GetSourcesRequest {
                    tenant_id: tenant.into(),
                })
                .await?,
        )
    }

    /// Apply one Gateway-authorized source command under the tenant fence.
    ///
    /// # Errors
    /// Fails for conflicts, unauthorized or invalid commands and RPC errors.
    pub async fn change_tenant_source(
        &self,
        tenant: &str,
        author: &str,
        expected_revision: &str,
        change: &SourceChange,
    ) -> Result<Sources> {
        decode(
            self.clone()
                .change_source(ChangeSourceRequest {
                    tenant_id: tenant.into(),
                    author: author.into(),
                    expected_revision: expected_revision.into(),
                    change_json: serde_json::to_vec(change)?,
                })
                .await?,
        )
    }
}
