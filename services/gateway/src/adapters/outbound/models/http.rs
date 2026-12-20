//! Resolve once, reject mixed answers and pin TLS to the approved set.
use std::net::{IpAddr, SocketAddr};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use galadril_registry::domain::models::{
    Authentication, ModelPlan, ProviderConnection,
};
use reqwest::header::HeaderValue;
use reqwest::{Client, RequestBuilder, Url};
use secrecy::{ExposeSecret, SecretString};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio::sync::Mutex;

use super::super::polis::public_address;
use super::super::scribe::bounded_body;
use super::protocol::Invocation;
use crate::application::ports::models::{ModelTransport, Prediction, Usage};
use crate::application::usecases::control_plane::models::execution::public_plan;
use crate::application::usecases::vault::envelope::PrivateText;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Route {
    tenant: String,
    host: String,
    port: u16,
    address: IpAddr,
    ca_pem: Option<String>,
}

#[async_trait::async_trait]
trait Resolve: Send + Sync {
    async fn lookup(&self, host: &str, port: u16) -> Result<Vec<SocketAddr>>;
}

struct SystemResolver;

#[async_trait::async_trait]
impl Resolve for SystemResolver {
    async fn lookup(&self, host: &str, port: u16) -> Result<Vec<SocketAddr>> {
        Ok(tokio::net::lookup_host((host, port))
            .await?
            .take(17)
            .collect())
    }
}

pub(super) struct ModelHttp {
    resolve: Box<dyn Resolve>,
    private: Vec<Route>,
    ray: Option<(String, SecretString, Client)>,
    rate: Mutex<(Instant, u32)>,
}

fn client() -> reqwest::ClientBuilder {
    Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never())
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(90))
}

fn private(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v) => v.is_private(),
        IpAddr::V6(v) => {
            v.is_unique_local() &&
                v.segments() != [0xfd00, 0x0ec2, 0, 0, 0, 0, 0, 0x0254]
        },
    }
}

impl ModelHttp {
    pub(super) fn new(
        url: Option<String>,
        key: Option<SecretString>,
        routes: Option<&str>,
    ) -> Result<Self> {
        let ray = match (url, key) {
            (Some(url), Some(key)) => {
                ensure!(
                    matches!(
                        url.as_str(),
                        "http://127.0.0.1:8409" | "http://vision-models:8409"
                    ),
                    "Unapproved Vision ingress"
                );
                Some((
                    format!("{url}/internal/models/execute"),
                    key,
                    client().build()?,
                ))
            },
            (None, None) => None,
            _ => anyhow::bail!("Incomplete Vision configuration"),
        };
        let private: Vec<Route> =
            serde_json::from_str(routes.unwrap_or("[]"))?;
        ensure!(
            private.len() <= 1024 &&
                private.iter().all(
                    |route| self::private(route.address) && route.port > 0
                ),
            "Invalid private routes"
        );
        for route in &private {
            ensure!(
                crate::domain::validate_tenant_id(&route.tenant)? ==
                    route.tenant,
                "Invalid route owner"
            );
            if let Some(pem) = &route.ca_pem {
                ensure!(
                    pem.len() <= 16_384 &&
                        pem.trim()
                            .starts_with("-----BEGIN CERTIFICATE-----") &&
                        pem.trim().ends_with("-----END CERTIFICATE-----") &&
                        reqwest::Certificate::from_pem_bundle(
                            pem.as_bytes()
                        )?
                        .len() ==
                            1,
                    "Invalid provider CA"
                );
            }
        }
        Ok(Self {
            resolve: Box::new(SystemResolver),
            private,
            ray,
            rate: Mutex::new((Instant::now(), 0)),
        })
    }

    fn allowed(&self, tenant: &str, host: &str, addr: SocketAddr) -> bool {
        let mut routes =
            self.private.iter().filter(|route| route.host == host);
        if routes.clone().next().is_some() {
            return routes.any(|route| {
                route.tenant == tenant &&
                    route.port == addr.port() &&
                    route.address == addr.ip()
            });
        }
        public_address(addr.ip()) &&
            !matches!(addr.ip(),IpAddr::V4(ip) if matches!(ip.octets(),[192,0,0,_]|[192,88,99,_]|[168,63,129,16]))
    }

    async fn request(
        &self,
        tenant: &str,
        connection: &ProviderConnection,
        secret: &PrivateText,
        path: &str,
        probe: bool,
    ) -> Result<RequestBuilder> {
        {
            let mut rate = self.rate.lock().await;
            if rate.0.elapsed() >= Duration::from_secs(1) {
                *rate = (Instant::now(), 0);
            }
            ensure!(rate.1 < 64, "Model request limit");
            rate.1 += 1;
        }
        connection.validate()?;
        let url = Url::parse(&connection.endpoint)?;
        let host = url.domain().context("Missing model host")?;
        let port = url.port_or_known_default().context("Invalid port")?;
        let addresses = tokio::time::timeout(
            Duration::from_secs(3),
            self.resolve.lookup(host, port),
        )
        .await??;
        ensure!(
            (1..=16).contains(&addresses.len()) &&
                addresses.iter().all(|address| address.port() == port &&
                    self.allowed(tenant, host, *address)),
            "Model destination unavailable"
        );
        let mut builder =
            client().https_only(true).resolve_to_addrs(host, &addresses);
        let roots = self
            .private
            .iter()
            .filter(|route| {
                route.tenant == tenant &&
                    route.host == host &&
                    route.port == port &&
                    addresses
                        .iter()
                        .any(|address| address.ip() == route.address)
            })
            .filter_map(|route| route.ca_pem.as_deref())
            .map(|pem| reqwest::Certificate::from_pem(pem.as_bytes()))
            .collect::<Result<Vec<_>, _>>()?;
        if !roots.is_empty() {
            builder = builder.tls_certs_only(roots);
        }
        let value = secret.expose_secret();
        if connection.auth == Authentication::Mtls {
            builder = builder
                .identity(reqwest::Identity::from_pem(value.as_bytes())?);
        }
        let http = builder.build()?;
        let target =
            format!("{}/{}", connection.endpoint.trim_end_matches('/'), path);
        let call = if probe {
            http.get(target)
        } else {
            http.post(target)
        };
        Ok(match connection.auth {
            Authentication::Bearer => call.bearer_auth(value),
            Authentication::Basic => {
                let (user, password) = value
                    .split_once(':')
                    .context("Invalid basic authentication")?;
                ensure!(
                    !user.is_empty() && !password.is_empty(),
                    "Missing basic credentials"
                );
                call.basic_auth(user, Some(password))
            },
            Authentication::ApiKey => {
                let mut header = HeaderValue::from_str(value)?;
                header.set_sensitive(true);
                call.header("x-api-key", header)
            },
            Authentication::Mtls => call,
        })
    }
}

#[async_trait::async_trait]
impl ModelTransport for ModelHttp {
    async fn probe(
        &self,
        tenant: &str,
        connection: &ProviderConnection,
        secret: &PrivateText,
        discover: bool,
    ) -> Result<Value> {
        let response = self
            .request(tenant, connection, secret, "models", true)
            .await?
            .timeout(Duration::from_secs(10))
            .send()
            .await?;
        ensure!(response.status().is_success(), "Model probe failed");
        if !discover {
            return Ok(Value::Bool(true));
        }
        let bytes = bounded_body(response, 2 * 1024 * 1024).await?;
        let data =
            super::discovery::catalog(&serde_json::from_slice(&bytes)?)?;
        ensure!(
            !reflected(&data, connection.auth, secret.expose_secret()),
            "Invalid model catalog"
        );
        Ok(data)
    }

    async fn remote(
        &self,
        owner: &str,
        plan: &ModelPlan,
        connection: &ProviderConnection,
        secret: &PrivateText,
        input: Value,
    ) -> Result<Prediction> {
        let invocation = Invocation::new(plan, &connection.protocol, input)?;
        let call = self
            .request(owner, connection, secret, invocation.path, false)
            .await?;
        let response = call.json(&invocation.body).send().await?;
        ensure!(response.status().is_success(), "Model unavailable");
        let body = bounded_body(response, 8 * 1024 * 1024).await?;
        let decoded: Value = serde_json::from_slice(&body)?;
        let output = invocation.output(plan, &decoded)?;
        ensure!(
            !reflected(&output, connection.auth, secret.expose_secret()),
            "Invalid model output"
        );
        Ok(Prediction {
            output,
            usage: meter(&decoded),
        })
    }

    async fn ray(&self, plan: &ModelPlan, input: Value) -> Result<Prediction> {
        let (url, key, http) = self.ray.as_ref().context("Ray unavailable")?;
        let expected = if plan.execution.capability ==
            galadril_registry::domain::models::Capability::Embedding &&
            input.get("query") == Some(&Value::Bool(true))
        {
            &plan
                .query
                .as_ref()
                .context("Missing query route")?
                .execution
        } else {
            &plan.execution
        };
        let payload = json!({
            "tenant": plan.execution.tenant,
            "capability": plan.execution.capability,
            "slot": plan.execution.slot,
            "plan": public_plan(plan)?,
            "input": input
        });
        let response = http
            .post(url)
            .bearer_auth(key.expose_secret())
            .json(&payload)
            .header(
                "x-galadril-model-deadline",
                crate::adapters::model_deadline::ray_deadline()?.to_string(),
            )
            .send()
            .await?;
        ensure!(response.status().is_success(), "Ray inference unavailable");
        let mut value: Value = serde_json::from_slice(
            &bounded_body(response, 8 * 1024 * 1024).await?,
        )?;
        ensure!(
            value.get("execution") == Some(&serde_json::to_value(expected)?),
            "Ray execution mismatch"
        );
        let output = value
            .get_mut("output")
            .map(Value::take)
            .context("Missing Ray response")?;
        Ok(Prediction {
            output,
            usage: meter(&value),
        })
    }
}

fn reflected(body: &Value, auth: Authentication, secret: &str) -> bool {
    use base64::Engine as _;
    use base64::engine::general_purpose::STANDARD;
    use secrecy::zeroize::Zeroizing;
    let basic = (auth == Authentication::Basic)
        .then(|| Zeroizing::new(STANDARD.encode(secret)));
    let password = (auth == Authentication::Basic)
        .then(|| secret.split_once(':').map(|(_, password)| password))
        .flatten();
    let matches = |text: &str| {
        text.contains(secret) ||
            basic
                .as_ref()
                .is_some_and(|encoded| text.contains(encoded.as_str())) ||
            password.is_some_and(|password| text.contains(password))
    };
    contains(body, &matches)
}

fn contains(body: &Value, matches: &impl Fn(&str) -> bool) -> bool {
    match body {
        Value::Object(object) => object
            .iter()
            .any(|(key, value)| matches(key) || contains(value, matches)),
        Value::Array(values) => {
            values.iter().any(|value| contains(value, matches))
        },
        Value::String(value) => matches(value),
        _ => false,
    }
}

fn meter(body: &Value) -> Usage {
    let tokens = body
        .pointer("/usage/total_tokens")
        .and_then(Value::as_i64)
        .or_else(|| {
            let usage =
                body.pointer("/meta/tokens").or_else(|| body.get("usage"))?;
            let input = usage.get("input_tokens")?.as_i64()?;
            let output =
                usage.get("output_tokens").map_or(Some(0), Value::as_i64)?;
            input.checked_add(output)
        })
        .filter(|count| *count >= 0);
    let price = body
        .pointer("/usage/cost")
        .and_then(Value::as_f64)
        .filter(|value| value.is_finite() && (0.0..=1e9).contains(value));
    let unit = body
        .pointer("/usage/currency")
        .and_then(Value::as_str)
        .filter(|code| {
            code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase())
        });
    let (cost, currency) = match price.zip(unit) {
        Some((price, unit)) => (Some(price), Some(unit.to_owned())),
        None => (None, None),
    };
    Usage {
        tokens,
        cost,
        currency,
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/model_destinations.rs"]
mod tests;

#[cfg(test)]
#[path = "../../../../tests/support/model_https.rs"]
mod https;

#[cfg(test)]
mod ray_receipts {
    use axum::routing::post;
    use axum::{Json, Router};
    use galadril_registry::domain::models::{Capability, ModelRoute};

    use super::*;
    use crate::application::usecases::embedding::tests::fixture_plan;

    #[tokio::test]
    async fn only_the_requested_encoder_can_attest_a_ray_result() -> Result<()>
    {
        let mut plan = fixture_plan()?;
        plan.execution.capability = Capability::Embedding;
        let mut query = plan.execution.clone();
        query.deployment = "query".into();
        query.model = "query-encoder".into();
        plan.query = Some(ModelRoute {
            execution: query.clone(),
            definition: plan.definition.clone(),
            target: plan.target.clone(),
        });
        let mut transport = ModelHttp::new(None, None, None)?;
        for (role, receipt, accepted) in [
            (true, &plan.execution, false),
            (false, &query, false),
            (true, &query, true),
            (false, &plan.execution, true),
        ] {
            let response = json!({"execution":receipt,"output":{}});
            let app = Router::new().route(
                "/",
                post(move |headers: axum::http::HeaderMap| async move {
                    let expires_at = headers
                        .get("x-galadril-model-deadline")
                        .and_then(|value| value.to_str().ok())
                        .and_then(|value| value.parse::<i64>().ok());
                    if expires_at.is_some_and(|value| {
                        (1..=5_000).contains(
                            &(value - chrono::Utc::now().timestamp_millis()),
                        )
                    }) {
                        Json(response)
                    } else {
                        Json(Value::Null)
                    }
                }),
            );
            let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
            transport.ray = Some((
                format!("http://{}", socket.local_addr()?),
                SecretString::from("fixture"),
                client().build()?,
            ));
            let server =
                tokio::spawn(async move { axum::serve(socket, app).await });
            let result = crate::adapters::model_deadline::within(
                tokio::time::Instant::now() + Duration::from_secs(5),
                transport.ray(&plan, json!({"query":role})),
            )
            .await;
            server.abort();
            assert_eq!(result.is_ok(), accepted);
        }
        Ok(())
    }
}
