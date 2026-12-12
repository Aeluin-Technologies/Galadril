//! Private extension bridge keeps authenticated actors out of model arguments.

use std::io::Read as _;
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use galadril_registry::domain::marketplace::InstallationValues;
use secrecy::{ExposeSecret, SecretString};
use serde::Deserialize;
use serde_json::Value;

use crate::application::ports::extension::{
    ExtensionRejection, ExtensionService, ExtensionServices, ServiceBinding,
};

const MAX_CONFIG_BYTES: usize = 64 * 1024;
const MAX_KEY_BYTES: usize = 4096;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DeploymentServices {
    version: u8,
    services: Vec<DeploymentService>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DeploymentService {
    url: String,
    key_file: String,
    binding: ServiceBinding,
}

pub struct ExtensionClient {
    client: reqwest::Client,
    endpoint: String,
    key: SecretString,
    binding: ServiceBinding,
}

impl ExtensionClient {
    pub fn new(
        endpoint: &str,
        key: SecretString,
        binding: ServiceBinding,
    ) -> Result<Self> {
        let url = reqwest::Url::parse(endpoint)?;
        ensure!(
            matches!(url.scheme(), "http" | "https") &&
                url.host_str().is_some() &&
                url.username().is_empty() &&
                url.password().is_none() &&
                url.query().is_none() &&
                url.fragment().is_none() &&
                matches!(url.path(), "" | "/") &&
                (32..=MAX_KEY_BYTES).contains(&key.expose_secret().len()) &&
                key.expose_secret()
                    .bytes()
                    .all(|byte| byte.is_ascii_graphic()),
            "Invalid extension service configuration"
        );
        Ok(Self {
            client: reqwest::Client::builder()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(5))
                .timeout(Duration::from_secs(180))
                .no_proxy()
                .build()?,
            endpoint: format!("{}/operation", endpoint.trim_end_matches('/')),
            key,
            binding: binding.validate()?,
        })
    }

    #[cfg(test)]
    pub fn fixture_for(
        endpoint: &str,
        key: SecretString,
        actor: &str,
    ) -> Result<Self> {
        Self::new(
            endpoint,
            key,
            ServiceBinding::parse(
                r#"{"protocol":1,"capability":"fixture.observe","version":"1","resource":"resource","group":"samples","issuer":"service:fixture","allowed_actions":["accounts","rotate"],"read_actions":["accounts"],"installation_protocol":1}"#,
                actor,
            )?,
        )
    }

    /// Builds private bridges exclusively from operator deployment settings.
    pub fn from_environment() -> Result<ExtensionServices> {
        let Some(configuration) = std::env::var_os("EXTENSION_SERVICES_FILE")
        else {
            return Ok(ExtensionServices::default());
        };
        let document =
            read_bounded_file(Path::new(&configuration), MAX_CONFIG_BYTES)?;
        Self::from_deployment(&document)
    }

    fn from_deployment(document: &str) -> Result<ExtensionServices> {
        let config: DeploymentServices = serde_json::from_str(document)?;
        ensure!(
            config.version == 1 &&
                config.services.len() <= ExtensionServices::MAX_SERVICES,
            "Invalid private extension service collection"
        );
        let mut clients: Vec<Arc<dyn ExtensionService>> = Vec::new();
        for service in config.services {
            let key = read_bounded_file(
                Path::new(&service.key_file),
                MAX_KEY_BYTES,
            )?;
            let key = key.trim();
            ensure!(
                !clients.iter().any(|client| client.authenticates(key)),
                "Duplicate private extension service credential"
            );
            clients.push(Arc::new(Self::new(
                &service.url,
                SecretString::from(key.to_owned()),
                service.binding,
            )?));
        }
        ExtensionServices::new(clients)
    }
}

fn read_bounded_file(path: &Path, max_bytes: usize) -> Result<String> {
    ensure!(
        path.is_absolute(),
        "Private extension configuration paths must be absolute"
    );
    ensure!(
        std::fs::metadata(path)?.is_file(),
        "Invalid extension configuration file"
    );
    let file = std::fs::File::open(path)?;
    ensure!(
        file.metadata()?.is_file(),
        "Invalid extension configuration file"
    );
    let mut buffer = String::new();
    file.take((max_bytes + 1) as u64)
        .read_to_string(&mut buffer)?;
    ensure!(
        buffer.len() <= max_bytes,
        "Extension configuration file exceeds limit"
    );
    Ok(buffer)
}

#[async_trait::async_trait]
impl ExtensionService for ExtensionClient {
    fn binding(&self) -> &ServiceBinding {
        &self.binding
    }

    fn authenticates(&self, supplied: &str) -> bool {
        let expected = self.key.expose_secret().as_bytes();
        supplied.len() == expected.len() &&
            supplied
                .as_bytes()
                .iter()
                .zip(expected)
                .fold(0_u8, |difference, (left, right)| {
                    difference | (left ^ right)
                }) ==
                0
    }

    #[tracing::instrument(skip_all, name = "extension.bridge")]
    async fn operation(
        &self,
        tenant: &str,
        user: &str,
        request: &Value,
        installation: Option<&InstallationValues>,
    ) -> Result<Value> {
        ensure!(self.binding.serves(tenant), ExtensionRejection::Forbidden);
        ensure!(
            self.binding.permits_installation(installation),
            ExtensionRejection::Forbidden
        );
        ensure!(
            request
                .get("operation")
                .and_then(Value::as_str)
                .is_some_and(|action| self.binding.permits_action(action)),
            ExtensionRejection::Forbidden
        );
        ensure!(
            request.get("installation").is_none() &&
                request.get("installation_json").is_none(),
            ExtensionRejection::Forbidden
        );
        let body = serde_json::to_vec(request)?;
        ensure!(
            body.len() <= 16 * 1024 * 1024,
            "Extension request exceeds limit"
        );
        let mut outbound = self
            .client
            .post(&self.endpoint)
            .header("x-extension-key", self.key.expose_secret())
            .header("x-extension-tenant", tenant)
            .header("x-extension-user", user)
            .header("x-extension-delegated", "false")
            .header(reqwest::header::CONTENT_TYPE, "application/json")
            .body(body);
        if let Some(parameters) =
            installation.filter(|parameters| !parameters.is_empty())
        {
            let encoded =
                URL_SAFE_NO_PAD.encode(serde_json::to_vec(parameters)?);
            let mut context =
                reqwest::header::HeaderValue::from_str(&encoded)?;
            context.set_sensitive(true);
            outbound = outbound.header("x-extension-installation", context);
        }
        let mut response = outbound
            .send()
            .await
            .map_err(|_| anyhow::anyhow!("Extension service unavailable"))?;
        if response.status() == reqwest::StatusCode::FORBIDDEN {
            return Err(ExtensionRejection::Forbidden.into());
        }
        let success = response.status().is_success();
        let mut output = Vec::new();
        while let Some(chunk) = response
            .chunk()
            .await
            .map_err(|_| anyhow::anyhow!("Extension response unavailable"))?
        {
            ensure!(
                output.len() + chunk.len() <= 16 * 1024 * 1024,
                "Extension response exceeds limit"
            );
            output.extend_from_slice(&chunk);
        }
        if !success {
            let payload: Value =
                serde_json::from_slice(&output).unwrap_or(Value::Null);
            let rejection = match payload.get("detail").and_then(Value::as_str)
            {
                Some("AUTHENTICATION_FAILED") => {
                    ExtensionRejection::AuthenticationFailed
                },
                Some("TLS_FAILED") => ExtensionRejection::TlsFailed,
                Some("CONNECTION_UNAVAILABLE") => {
                    ExtensionRejection::ConnectionUnavailable
                },
                _ => anyhow::bail!("Extension operation rejected"),
            };
            return Err(rejection.into());
        }
        serde_json::from_slice(&output).map_err(|_| {
            anyhow::anyhow!("Invalid eextension service response")
        })
    }
}
