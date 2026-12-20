//! Fixed deployment endpoints resolve existing Gateway capabilities on every
//! use.
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};
use galadril_execution_protocol::client::Delegation;

use crate::ports::Authorizer;

pub struct Gateway {
    client: reqwest::Client,
    endpoint: String,
}

impl Gateway {
    /// Pins delegation requests to the configured Gateway origin.
    ///
    /// # Errors
    ///
    /// Rejects malformed or non-HTTP origins and origins with credentials,
    /// a non-root path, query, or fragment. Propagates client setup errors.
    pub fn new(endpoint: &str) -> Result<Self> {
        let url = reqwest::Url::parse(endpoint)?;
        ensure!(
            matches!(url.scheme(), "http" | "https") &&
                url.host_str().is_some() &&
                url.username().is_empty() &&
                url.password().is_none() &&
                url.query().is_none() &&
                url.fragment().is_none() &&
                matches!(url.path(), "" | "/"),
            "Invalid Gateway endpoint"
        );
        Ok(Self {
            client: reqwest::Client::builder()
                .no_proxy()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(3))
                .timeout(Duration::from_secs(10))
                .build()?,
            endpoint: format!(
                "{}/internal/document-compiler/authorize",
                endpoint.trim_end_matches('/')
            ),
        })
    }
}

#[async_trait::async_trait]
impl Authorizer for Gateway {
    #[tracing::instrument(skip_all, name = "document_compiler.authorize")]
    async fn authorize(
        &self,
        capability: &str,
        request: AuthorizationRequest,
    ) -> Result<Grant> {
        Ok(self.check(capability, request, None).await?.0)
    }
}

impl Gateway {
    pub(super) async fn delegate(
        &self,
        scope: &crate::ports::ExecutionScope<'_>,
        input: [u8; 32],
    ) -> Result<Delegation> {
        let request = AuthorizationRequest {
            action: Action::Use,
            template: Some(scope.policy.clone()),
        };
        let (current, delegation) =
            self.check(scope.capability, request, Some(input)).await?;
        ensure!(&current == scope.grant, "Authorization changed");
        delegation.context("Missing execution grant")
    }

    async fn check(
        &self,
        capability: &str,
        request: AuthorizationRequest,
        input: Option<[u8; 32]>,
    ) -> Result<(Grant, Option<Delegation>)> {
        let binding = request.action == Action::Bind;
        let mut outbound =
            self.client.post(&self.endpoint).bearer_auth(capability);
        if let Some(hash) = input {
            outbound = outbound.header(
                "x-galadril-execution-input",
                serde_json::to_string(&hash)?,
            );
        }
        if binding || input.is_some() {
            let key = std::env::var("DOCUMENT_COMPILER_BINDING_KEY")?;
            ensure!(key.len() == 64, "Invalid compiler binding key");
            let mut header = reqwest::header::HeaderValue::from_str(&key)?;
            header.set_sensitive(true);
            outbound = outbound.header("x-galadril-compiler-binding", header);
        }
        let mut response = outbound.json(&request).send().await?;
        ensure!(response.status().is_success(), "Delegation denied");
        let mut bytes = Vec::with_capacity(1024);
        while let Some(chunk) = response.chunk().await? {
            ensure!(
                bytes.len() + chunk.len() <=
                    if binding { 16384 } else { 4096 },
                "Delegation response exceeds limit"
            );
            bytes.extend_from_slice(&chunk);
        }
        let grant: Grant = serde_json::from_slice(&bytes)?;
        galadril_document_compiler::domain::validate_tenant(&grant.tenant)?;
        ensure!(
            !grant.actor.is_empty() &&
                grant.actor.len() <= 256 &&
                !grant.generation.is_empty() &&
                grant.generation.len() <= 64,
            "Invalid delegation"
        );
        let delegation = if input.is_some() {
            let mut values = response
                .headers()
                .get_all("x-galadril-execution-grant")
                .iter();
            let header = values.next().context("Execution denied")?;
            ensure!(
                values.next().is_none() && header.len() <= 8192,
                "Invalid execution grant"
            );
            Some(serde_json::from_slice(header.as_bytes())?)
        } else {
            None
        };
        Ok((grant, delegation))
    }
}
