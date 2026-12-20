//! Direct Tokio supervision keeps storage credentials outside worker
//! environments.
use std::path::Path;

use anyhow::Result;
use galadril_document_compiler::domain::Rendered;

use crate::ports::Sandbox;

pub struct ProcessSandbox {
    #[cfg(all(target_os = "linux", feature = "supervisor"))]
    supervisor: crate::supervisor::Supervisor,
}

impl ProcessSandbox {
    /// Prepares the isolated worker before the API can serve requests.
    ///
    /// # Errors
    ///
    /// Fails when the Linux supervisor feature is unavailable or the worker
    /// runtime cannot pass the supervisor's startup checks.
    pub async fn new(
        runtime: impl AsRef<Path>,
        state: impl AsRef<Path>,
    ) -> Result<Self> {
        #[cfg(all(target_os = "linux", feature = "supervisor"))]
        {
            Ok(Self {
                supervisor: crate::supervisor::Supervisor::new(runtime, state)
                    .await?,
            })
        }
        #[cfg(not(all(target_os = "linux", feature = "supervisor")))]
        {
            drop((runtime, state));
            anyhow::bail!("Document compilation requires the Linux supervisor")
        }
    }
}

#[async_trait::async_trait]
impl Sandbox for ProcessSandbox {
    async fn compile(
        &self,
        _scope: crate::ports::ExecutionScope<'_>,
        project: Rendered,
    ) -> Result<Vec<u8>> {
        #[cfg(all(target_os = "linux", feature = "supervisor"))]
        {
            let frame = serde_json::to_vec(&project)?;
            // Only the encoded frame stays alive during worker I/O.
            drop(project);
            self.supervisor.compile(&frame).await
        }
        #[cfg(not(all(target_os = "linux", feature = "supervisor")))]
        {
            drop(project);
            anyhow::bail!("Document compilation requires the Linux supervisor")
        }
    }
}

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
    if let Some(endpoint) =
        galadril_execution_protocol::client::configured_endpoint()?
    {
        return Ok(std::sync::Arc::new(
            RemoteSandbox::connect(&endpoint, gateway).await?,
        ));
    }
    Ok(std::sync::Arc::new(
        ProcessSandbox::new(
            std::env::var("DOCUMENT_COMPILER_WORKER_ROOTFS")?,
            std::env::var("DOCUMENT_COMPILER_WORKER_STATE").unwrap_or_else(
                |_| "/run/document-compiler-state/jobs".into(),
            ),
        )
        .await?,
    ))
}
