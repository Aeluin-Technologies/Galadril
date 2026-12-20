//! Only a fully authorized private execution request may reach the engine.
use std::path::Path;

use anyhow::Result;
use galadril_document_compiler::domain::Rendered;

use crate::ports::Sandbox;

/// Uses the current Gateway authority to authorize only the encoded project.
pub struct RemoteSandbox {
    gateway: std::sync::Arc<super::gateway::Gateway>,
    client: galadril_execution_protocol::client::Client,
}

impl RemoteSandbox {
    /// Connect to the operator-pinned private service.
    ///
    /// # Errors
    /// Missing credentials or an unavailable endpoint prevent startup.
    pub async fn connect(
        endpoint: &str,
        gateway: std::sync::Arc<super::gateway::Gateway>,
    ) -> Result<Self> {
        let client = galadril_execution_protocol::client::Client::connect(
            endpoint,
            "document-compiler",
            "workspace.v1",
            Path::new("/run/credentials/caller-document-compiler"),
        )
        .await?;
        Ok(Self { gateway, client })
    }
}

#[async_trait::async_trait]
impl Sandbox for RemoteSandbox {
    /// Request a fresh grant for the serialized project and verify its
    /// receipt.
    async fn compile(
        &self,
        scope: crate::ports::ExecutionScope<'_>,
        project: Rendered,
    ) -> Result<Vec<u8>> {
        let frame = serde_json::to_vec(&project)?;
        drop(project);
        let grant = self
            .gateway
            .delegate(&scope, galadril_execution_protocol::digest(&frame))
            .await?;
        self.client.run(&scope.grant.tenant, grant, frame).await
    }
}

/// Select the deployment before opening the job queue.
///
/// # Errors
/// A remote deployment never starts the local supervisor on failure.
pub async fn configured(
    gateway: std::sync::Arc<super::gateway::Gateway>,
) -> Result<std::sync::Arc<dyn Sandbox>> {
    let endpoint = galadril_execution_protocol::client::configured_endpoint()?;
    Ok(std::sync::Arc::new(
        RemoteSandbox::connect(&endpoint, gateway).await?,
    ))
}
