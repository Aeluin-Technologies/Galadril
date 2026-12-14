//! Private extension bridge keeps authenticated actors out of model arguments.

use std::io::Read as _;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use galadril_registry::domain::marketplace::InstallationValues;
use secrecy::zeroize::Zeroizing;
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
    key_slot: u8,
    binding: ServiceBinding,
}

impl DeploymentServices {
    fn parse(document: &str) -> Result<Self> {
        ensure!(
            document.len() <= MAX_CONFIG_BYTES,
            "Oversized deployment configuration"
        );
        let config: Self = serde_json::from_str(document)?;
        ensure!(
            config.version == 1 &&
                config.services.len() <= ExtensionServices::MAX_SERVICES,
            "Invalid private extension service collection"
        );
        let mut slots = std::collections::BTreeSet::new();
        for service in &config.services {
            ensure!(
                usize::from(service.key_slot) <
                    ExtensionServices::MAX_SERVICES &&
                    slots.insert(service.key_slot),
                "Invalid or duplicate extension credential slot"
            );
        }
        Ok(config)
    }
}

pub struct ExtensionClient {
    client: reqwest::Client,
    endpoint: String,
    key: SecretString,
    workload_key: Option<SecretString>,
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
            workload_key: None,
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
        let path =
            configuration_file(configuration.to_str().ok_or_else(|| {
                anyhow::anyhow!("Invalid deployment mount")
            })?)?;
        let document = read_bounded_file(path, MAX_CONFIG_BYTES)?;
        let config = DeploymentServices::parse(&document)?;
        let mut clients: Vec<Arc<dyn ExtensionService>> = Vec::new();
        let mut fingerprints = std::collections::HashSet::new();
        for service in config.services {
            let origin = std::env::var(format!(
                "EXTENSION_SERVICE_ORIGIN_{}",
                service.key_slot
            ))
            .ok();
            let path = credential_file(
                service.key_slot,
                &service.url,
                origin.as_deref(),
            )?;
            let key = read_bounded_file(&path, MAX_KEY_BYTES)?;
            let key = key.trim();
            use sha2::Digest as _;
            ensure!(
                fingerprints.insert(sha2::Sha256::digest(key.as_bytes())),
                "Duplicate private extension service credential"
            );
            let mut client = Self::new(
                &service.url,
                SecretString::from(key.to_owned()),
                service.binding,
            )?;
            if client.binding.uses_credentials() {
                let mount = Path::new("/run/galadril-credential-keys")
                    .join(service.key_slot.to_string())
                    .join("credential-key");
                let material = read_bounded_file(&mount, MAX_KEY_BYTES)?;
                let secret = material.trim();
                ensure!(
                    (32..=MAX_KEY_BYTES).contains(&secret.len()) &&
                        secret.bytes().all(|byte| byte.is_ascii_graphic()) &&
                        fingerprints.insert(sha2::Sha256::digest(
                            secret.as_bytes()
                        )),
                    "Invalid or duplicate connector workload key"
                );
                client.workload_key =
                    Some(SecretString::from(secret.to_owned()));
            }
            clients.push(Arc::new(client));
        }
        ExtensionServices::new(clients)
    }
}

/// Only the Compose bind mount and the projected Kubernetes volume are inputs.
pub(crate) fn configuration_file(value: &str) -> Result<&'static Path> {
    const COMPOSE: &str = "/etc/galadril/extension-services.json";
    const PROJECTED: &str =
        "/run/galadril-extension-services/extension-services.json";
    match value {
        COMPOSE => Ok(Path::new(COMPOSE)),
        PROJECTED => Ok(Path::new(PROJECTED)),
        _ => anyhow::bail!("Unknown extension configuration mount"),
    }
}

/// The deployment pins a separate destination for each mounted credential.
pub(crate) fn credential_file(
    slot: u8,
    endpoint: &str,
    origin: Option<&str>,
) -> Result<PathBuf> {
    ensure!(
        usize::from(slot) < ExtensionServices::MAX_SERVICES &&
            origin == Some(endpoint),
        "Unapproved extension destination"
    );
    Ok(Path::new("/run/galadril-extension-keys")
        .join(slot.to_string())
        .join("service-key"))
}

fn read_bounded_file(
    path: &Path,
    max_bytes: usize,
) -> Result<Zeroizing<String>> {
    let root = path
        .parent()
        .ok_or_else(|| anyhow::anyhow!("Missing extension mount"))?;
    // Kubernetes projects through ..data. Resolve it once inside the immutable
    // mount.
    let target = path.canonicalize()?;
    ensure!(
        target.starts_with(root) &&
            target.file_name() == path.file_name() &&
            target.is_file(),
        "Invalid extension mount target"
    );
    let file = std::fs::File::open(&target)?;
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        let opened =
            std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))?;
        ensure!(opened == target, "Extension mount changed during open");
    }
    ensure!(
        file.metadata()?.is_file(),
        "Invalid extension configuration file"
    );
    let capacity = max_bytes
        .checked_add(1)
        .ok_or_else(|| anyhow::anyhow!("Invalid extension file limit"))?;
    let mut buffer = Zeroizing::new(String::with_capacity(capacity));
    file.take(u64::try_from(capacity)?)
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

    fn credential_reply_key(
        &self,
        body: &[u8],
        proof: &[u8],
    ) -> Option<secrecy::SecretBox<[u8; 32]>> {
        use ring::hmac;
        let material = self.workload_key.as_ref()?.expose_secret().as_bytes();
        let key = hmac::Key::new(hmac::HMAC_SHA256, material);
        let signed = [b"galadril.use.v1\0".as_slice(), body].concat();
        hmac::verify(&key, &signed, proof).ok()?;
        let mut response = hmac::Context::with_key(&key);
        response.update(b"galadril.reply.v1\0");
        response.update(body);
        let tag = response.sign();
        Some(secrecy::SecretBox::new(Box::new(
            tag.as_ref().try_into().ok()?,
        )))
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
        let mut key =
            reqwest::header::HeaderValue::from_str(self.key.expose_secret())?;
        key.set_sensitive(true);
        let mut outbound = self
            .client
            .post(&self.endpoint)
            .header("x-extension-key", key)
            .header("x-extension-tenant", tenant)
            .header("x-extension-user", user)
            .header("x-extension-delegated", "false")
            .header(reqwest::header::CONTENT_TYPE, "application/json")
            .body(body);
        if let Some(parameters) =
            installation.filter(|parameters| !parameters.is_empty())
        {
            let raw = Zeroizing::new(serde_json::to_vec(parameters)?);
            let encoded =
                Zeroizing::new(URL_SAFE_NO_PAD.encode(raw.as_slice()));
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

#[cfg(test)]
mod deployment_tests {
    use super::{DeploymentServices, MAX_CONFIG_BYTES};

    #[test]
    fn connector_proof_and_response_use_distinct_per_request_keys()
    -> anyhow::Result<()> {
        use secrecy::ExposeSecret as _;

        use super::{ExtensionClient, ExtensionService, SecretString};
        let mut service = ExtensionClient::fixture_for(
            "https://connector.example",
            SecretString::from("a".repeat(32)),
            r#"{"tenant":"tenant-a","user":"operator"}"#,
        )?;
        let body = b"fixture";
        let signature = [
            158, 98, 195, 238, 123, 98, 23, 67, 45, 53, 140, 37, 147, 166, 74,
            193, 49, 136, 185, 228, 140, 228, 46, 113, 10, 230, 248, 97, 97,
            152, 201, 155,
        ];
        let expected = [
            131, 190, 88, 251, 16, 115, 146, 151, 108, 244, 233, 123, 152,
            184, 163, 193, 165, 152, 109, 130, 136, 153, 105, 118, 82, 150,
            171, 183, 243, 154, 229, 24,
        ];
        assert!(service.credential_reply_key(body, &signature).is_none());
        service.workload_key = Some(SecretString::from("w".repeat(32)));
        assert!(
            service
                .credential_reply_key(b"changed", &signature)
                .is_none()
        );
        assert!(service.credential_reply_key(body, &expected).is_none());
        assert!(
            service
                .credential_reply_key(body, &signature)
                .is_some_and(|key| key.expose_secret() == &expected)
        );
        Ok(())
    }

    #[test]
    fn rejects_ambiguous_or_unbounded_deployment_documents() {
        assert!(
            DeploymentServices::parse(r#"{"version":1,"services":[]}"#)
                .is_ok()
        );
        for invalid in [
            r#"{"version":2,"services":[]}"#,
            r#"{"version":1,"services":[],"services":[]}"#,
            r#"{"version":1,"services":[],"key_file":"/etc/passwd"}"#,
            r#"{"version":1,"services":[{"url":"http://invalid","key_file":"/etc/passwd"}]}"#,
        ] {
            assert!(DeploymentServices::parse(invalid).is_err());
        }
        let padded = format!(
            r#"{{"version":1,"services":[]}}{}"#,
            " ".repeat(MAX_CONFIG_BYTES)
        );
        assert!(DeploymentServices::parse(&padded).is_err());
    }
}
