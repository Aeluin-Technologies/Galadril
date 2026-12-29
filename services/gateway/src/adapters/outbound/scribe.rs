//! Private HTTP agent adapter; Gateway owns persistence and delegated
//! authority.

use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, bail};
use futures::StreamExt as _;
use serde::Deserialize;
use serde_json::json;

use crate::application::ports::control_plane_store::{
    PluginGolPackage, PluginOntologyCatalog,
};
use crate::application::ports::conversation_agent::{
    AgentChunk, AgentModelCatalog, AgentRequest, AgentStream,
    ConversationAgent,
};
use crate::application::usecases::chat_tools::Capabilities;
use crate::config::ScribeRuntimeConfig;

pub struct ScribeAgent {
    client: reqwest::Client,
    base_endpoint: String,
    runs_endpoint: String,
    models_endpoint: String,
    capabilities: Arc<Capabilities>,
}

pub struct DisabledScribeAgent;

/// Chat may be disabled independently from pipeline catalog validation.
pub fn chat_agent(
    enabled: bool,
    runtime: Arc<dyn ConversationAgent>,
) -> Arc<dyn ConversationAgent> {
    if enabled {
        runtime
    } else {
        Arc::new(DisabledScribeAgent)
    }
}

#[async_trait::async_trait]
impl ConversationAgent for DisabledScribeAgent {
    async fn models(&self) -> Result<AgentModelCatalog> {
        Ok(AgentModelCatalog::default())
    }

    async fn start(&self, _request: AgentRequest<'_>) -> Result<AgentStream> {
        bail!("Scribe is disabled")
    }
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum RuntimeChunk {
    Content {
        content: String,
    },
    Activity {
        content: String,
    },
    Tool {
        content: String,
    },
    Completed {
        #[serde(default, rename = "content")]
        _content: String,
    },
    Failed {
        #[serde(default, rename = "content")]
        _content: String,
    },
}

/// Validates the configured origin and preserves its complete deployment
/// prefix.
fn scribe_base_endpoint(configured: &str) -> Result<String> {
    let endpoint =
        reqwest::Url::parse(configured).context("Invalid Scribe endpoint")?;
    anyhow::ensure!(
        matches!(endpoint.scheme(), "http" | "https") &&
            endpoint.username().is_empty() &&
            endpoint.password().is_none() &&
            endpoint.query().is_none() &&
            endpoint.fragment().is_none(),
        "Invalid Scribe endpoint"
    );
    Ok(endpoint.as_str().trim_end_matches('/').to_owned())
}

fn model_tenant(tenant: &str) -> Result<&str> {
    anyhow::ensure!(
        crate::domain::validate_tenant_id(tenant)? == tenant,
        "Noncanonical model tenant"
    );
    Ok(tenant)
}

impl ScribeAgent {
    #[tracing::instrument(skip_all)]
    async fn send_document(
        &self,
        tenant: Option<&str>,
        operation: crate::application::ports::conversation_agent::DocumentOperation,
        request: serde_json::Value,
    ) -> Result<serde_json::Value> {
        let url =
            format!("{}/documents/{}", self.base_endpoint, operation.path());
        let mut call = self.client.post(url);
        if let Some(tenant) = tenant {
            call = call.header("x-galadril-model-tenant", tenant);
        }
        let response = call
            .timeout(Duration::from_secs(180))
            .json(&request)
            .send()
            .await
            .context("Document inference transport unavailable")?;
        anyhow::ensure!(
            response.status().is_success(),
            "Document inference unavailable"
        );
        let limit = match operation {
            crate::application::ports::conversation_agent::DocumentOperation::Redact => crate::domain::redaction::MAX_WIRE_BYTES,
            _ => 8_388_608,
        };
        let body = bounded_body(response, limit)
            .await
            .context("Document inference response unavailable")?;
        serde_json::from_slice(&body)
            .context("Invalid document inference response")
    }

    pub fn new(
        config: &ScribeRuntimeConfig,
        capabilities: Arc<Capabilities>,
    ) -> Result<Arc<Self>> {
        let base_endpoint = scribe_base_endpoint(&config.endpoint)?;
        Ok(Arc::new(Self {
            client: reqwest::Client::builder()
                .connect_timeout(Duration::from_secs(10))
                .timeout(Duration::from_secs(900))
                .redirect(reqwest::redirect::Policy::none())
                .build()?,
            runs_endpoint: format!("{base_endpoint}/runs"),
            models_endpoint: format!("{base_endpoint}/models"),
            base_endpoint,
            capabilities,
        }))
    }

    fn attachments(
        attachments: &[crate::application::ports::conversation_agent::AgentAttachment],
    ) -> Vec<serde_json::Value> {
        attachments
            .iter()
            .map(|attachment| {
                json!({
                    "kind": attachment.kind.as_str(),
                    "url": attachment.url,
                    "trusted_storage": true,
                    "sha256": attachment.sha256,
                    "media_type": attachment.media_type
                })
            })
            .collect()
    }
}

#[async_trait::async_trait]
impl PluginOntologyCatalog for ScribeAgent {
    #[tracing::instrument(skip_all, name = "scribe.gol.catalog")]
    async fn plugin_ontologies(&self) -> Result<Vec<PluginGolPackage>> {
        #[derive(Deserialize)]
        struct Inventory {
            packages: Vec<PluginGolPackage>,
        }
        let base = &self.base_endpoint;
        let data = fetch_catalog_body(
            &self.client,
            &format!("{base}/plugin-ontologies"),
            8 * 1024 * 1024,
        )
        .await?;
        let inventory: Inventory = serde_json::from_slice(&data)?;
        anyhow::ensure!(
            inventory.packages.len() <= 32,
            "Plugin ontology inventory exceeds limit"
        );
        Ok(inventory.packages)
    }
}

#[async_trait::async_trait]
impl ConversationAgent for ScribeAgent {
    #[tracing::instrument(skip_all)]
    async fn models_for(&self, owner: &str) -> Result<AgentModelCatalog> {
        anyhow::ensure!(
            owner.len() == 64 &&
                owner.bytes().all(|byte| byte.is_ascii_hexdigit()),
            "Invalid provider account owner"
        );
        fetch_models(
            &self.client,
            &format!("{}?owner={owner}", self.models_endpoint),
        )
        .await
    }

    #[tracing::instrument(skip_all)]
    async fn chatgpt_operation(
        &self,
        request: serde_json::Value,
    ) -> Result<serde_json::Value> {
        let endpoint = &self.base_endpoint;
        let response = self
            .client
            .post(format!("{endpoint}/openai/accounts"))
            .json(&request)
            .timeout(Duration::from_secs(35))
            .send()
            .await
            .context("ChatGPT account transport unavailable")?;
        anyhow::ensure!(
            response.status().is_success(),
            "ChatGPT account operation unavailable"
        );
        let body = bounded_body(response, 65_536)
            .await
            .context("ChatGPT account response unavailable")?;
        serde_json::from_slice(&body)
            .context("Invalid ChatGPT account response")
    }

    #[tracing::instrument(skip_all)]
    async fn document_operation(
        &self,
        operation: crate::application::ports::conversation_agent::DocumentOperation,
        request: serde_json::Value,
    ) -> Result<serde_json::Value> {
        self.send_document(None, operation, request).await
    }

    #[tracing::instrument(skip_all)]
    async fn tenant_document_operation(
        &self,
        tenant: &str,
        operation: crate::application::ports::conversation_agent::DocumentOperation,
        request: serde_json::Value,
    ) -> Result<serde_json::Value> {
        self.send_document(Some(model_tenant(tenant)?), operation, request)
            .await
    }

    async fn capabilities(
        &self,
    ) -> Result<crate::domain::capabilities::CapabilityCatalog> {
        let base = &self.base_endpoint;
        let bytes = fetch_catalog_body(
            &self.client,
            &format!("{base}/capabilities"),
            262144,
        )
        .await?;
        parse_scribe_catalog(&bytes)
    }

    async fn document_templates(
        &self,
    ) -> Result<Vec<galadril_document_compiler::tools::PluginTemplate>> {
        #[derive(Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Catalog {
            templates: Vec<galadril_document_compiler::tools::PluginTemplate>,
        }
        let base = &self.base_endpoint;
        let bytes = fetch_catalog_body(
            &self.client,
            &format!("{base}/document-templates"),
            12 * 1024 * 1024,
        )
        .await?;
        let catalog: Catalog = serde_json::from_slice(&bytes)?;
        anyhow::ensure!(
            catalog.templates.len() <= 128,
            "Plugin template catalog exceeds limit"
        );
        Ok(catalog.templates)
    }

    async fn pipeline_capabilities(
        &self,
    ) -> Result<crate::domain::capabilities::CapabilityCatalog> {
        let base = &self.base_endpoint;
        let bytes = fetch_catalog_body(
            &self.client,
            &format!("{base}/pipeline-capabilities"),
            262144,
        )
        .await?;
        let catalog =
            crate::domain::capabilities::CapabilityCatalog::parse(&bytes)?;
        anyhow::ensure!(
            catalog
                .capabilities
                .iter()
                .all(|item| item.targets.contains(
                    &crate::domain::capabilities::CapabilityTarget::Pipeline
                )),
            "Invalid pipeline capability target"
        );
        Ok(catalog)
    }

    async fn validate_pipeline_capabilities(
        &self,
        definition: &serde_json::Value,
    ) -> Result<()> {
        let base = &self.base_endpoint;
        let response = self
            .client
            .post(format!("{base}/pipeline/validate"))
            .json(&json!({"definition": definition}))
            .timeout(Duration::from_secs(15))
            .send()
            .await?;
        read_validation_response(response).await
    }

    async fn submit_generation(
        &self,
        tenant: &str,
        request: serde_json::Value,
    ) -> Result<()> {
        let endpoint = &self.base_endpoint;
        let response = self
            .client
            .post(format!("{endpoint}/generations"))
            .header("x-galadril-model-tenant", model_tenant(tenant)?)
            .json(&request)
            .timeout(Duration::from_secs(15))
            .send()
            .await
            .context("Scribe submission unavailable")?;
        anyhow::ensure!(
            response.status() == reqwest::StatusCode::ACCEPTED,
            "Scribe refused background generation"
        );
        Ok(())
    }

    async fn answer_generation(
        &self,
        id: &str,
        capability: &str,
        answer: serde_json::Value,
    ) -> Result<()> {
        anyhow::ensure!(
            id.len() == 32 && id.bytes().all(|byte| byte.is_ascii_hexdigit()),
            "Invalid generation identifier"
        );
        anyhow::ensure!(
            serde_json::to_vec(&answer)?.len() <= 65536,
            "Answer exceeds limit"
        );
        let endpoint = &self.base_endpoint;
        let response = self
            .client
            .post(format!("{endpoint}/generations/{id}/answers"))
            .bearer_auth(capability)
            .json(&answer)
            .timeout(Duration::from_secs(15))
            .send()
            .await
            .context("Scribe interaction unavailable")?;
        anyhow::ensure!(
            response.status().is_success(),
            "Scribe response rejected"
        );
        Ok(())
    }

    async fn cancel_generation(
        &self,
        id: &str,
        capability: &str,
    ) -> Result<()> {
        anyhow::ensure!(
            id.len() == 32 && id.bytes().all(|byte| byte.is_ascii_hexdigit()),
            "Invalid generation identifier"
        );
        let endpoint = &self.base_endpoint;
        let response = self
            .client
            .post(format!("{endpoint}/generations/{id}/cancel"))
            .bearer_auth(capability)
            .timeout(Duration::from_secs(10))
            .send()
            .await
            .context("Scribe cancellation unavailable")?;
        anyhow::ensure!(
            response.status().is_success() ||
                response.status() == reqwest::StatusCode::NOT_FOUND,
            "Scribe cancellation refused"
        );
        Ok(())
    }

    async fn models(&self) -> Result<AgentModelCatalog> {
        fetch_models(&self.client, &self.models_endpoint).await
    }

    async fn start(&self, request: AgentRequest<'_>) -> Result<AgentStream> {
        let lease = self.capabilities.delegate(&request)?;
        let history = request
            .history
            .iter()
            .map(|message| {
                json!({
                    "role": message.role.as_str(), "content": message.content,
                    "attachments": Self::attachments(&message.attachments),
                })
            })
            .collect::<Vec<_>>();
        let response = self.client.post(&self.runs_endpoint)
            .header("x-galadril-model-tenant", model_tenant(request.tenant_id)?)
            .json(&json!({"prompt": request.prompt, "model_alias": request.model_alias,
                "reasoning_effort": request.reasoning_effort,
                "history": history, "attachments": Self::attachments(&request.attachments),
                "capability": lease.token()}))
            .send().await.context("Scribe transport failed")?;
        anyhow::ensure!(
            response.status().is_success(),
            "Scribe refused generation"
        );
        let mut decoded = decode_stream(
            response
                .bytes_stream()
                .map(|part| part.context("Scribe stream interrupted")),
        );
        let stream = async_stream::try_stream! {
            let _lease = lease;
            while let Some(chunk) = decoded.next().await {
                yield chunk?;
            }
        };
        Ok(Box::pin(stream))
    }
}

fn parse_scribe_catalog(
    bytes: &[u8],
) -> Result<crate::domain::capabilities::CapabilityCatalog> {
    let catalog =
        crate::domain::capabilities::CapabilityCatalog::parse(bytes)?;
    anyhow::ensure!(
        catalog.capabilities.iter().all(|item| item
            .targets
            .contains(&crate::domain::capabilities::CapabilityTarget::Scribe)),
        "Invalid Scribe capability target"
    );
    Ok(catalog)
}

async fn fetch_catalog_body(
    client: &reqwest::Client,
    endpoint: &str,
    max_bytes: usize,
) -> Result<Vec<u8>> {
    let response = client
        .get(endpoint)
        .timeout(Duration::from_secs(10))
        .send()
        .await
        .context("Scribe catalog transport failed")?;
    anyhow::ensure!(
        response.status().is_success(),
        "Scribe catalog unavailable"
    );
    bounded_body(response, max_bytes).await
}

/// Rejects oversized bodies even when the response has no length hint.
pub(super) async fn bounded_body(
    mut response: reqwest::Response,
    max_bytes: usize,
) -> Result<Vec<u8>> {
    let advertised =
        response.content_length().map(usize::try_from).transpose()?;
    anyhow::ensure!(
        advertised.is_none_or(|length| length <= max_bytes),
        "Scribe response exceeds limit"
    );
    let capacity = advertised.unwrap_or(max_bytes).min(4096);
    let mut body = Vec::with_capacity(capacity);
    while let Some(chunk) = response
        .chunk()
        .await
        .context("Scribe response interrupted")?
    {
        let length = body.len().saturating_add(chunk.len());
        anyhow::ensure!(length <= max_bytes, "Scribe response exceeds limit");
        // Geometric growth stays inside the wire budget even near the limit.
        if length > body.capacity() {
            let capacity =
                body.capacity().saturating_mul(2).max(length).min(max_bytes);
            body.reserve_exact(capacity - body.len());
        }
        body.extend_from_slice(&chunk);
    }
    Ok(body)
}

async fn read_validation_response(response: reqwest::Response) -> Result<()> {
    anyhow::ensure!(
        response.status().is_success(),
        "Pipeline capabilities are unavailable or incompatible"
    );
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Validation {
        valid: bool,
    }
    let body = bounded_body(response, 4096).await?;
    let result: Validation = serde_json::from_slice(&body).map_err(|_| {
        anyhow::anyhow!("Invalid pipeline validation response")
    })?;
    anyhow::ensure!(
        result.valid,
        "Pipeline capabilities are unavailable or incompatible"
    );
    Ok(())
}

/// Bounds catalog reads independently from the long-lived generation timeout.
async fn fetch_models(
    client: &reqwest::Client,
    endpoint: &str,
) -> Result<AgentModelCatalog> {
    let body = fetch_catalog_body(client, endpoint, 65536).await?;
    let catalog: AgentModelCatalog = serde_json::from_slice(&body)
        .map_err(|_| anyhow::anyhow!("Invalid Scribe catalog"))?;
    anyhow::ensure!(
        catalog.models.len() <= 64,
        "Scribe model count exceeds limit"
    );
    Ok(catalog)
}

/// Bounds individual frames while retaining the transport's zero-copy chunks.
fn decode_stream<B, S>(input: S) -> AgentStream
where
    B: AsRef<[u8]> + Send + 'static,
    S: futures::Stream<Item = Result<B>> + Send + 'static,
{
    Box::pin(async_stream::try_stream! {
        let mut input = Box::pin(input);
        let mut buffer = Vec::new();
        let mut completed = false;
        while let Some(part) = input.next().await {
            let part = part?;
            for frame in part.as_ref().split_inclusive(|byte| *byte == b'\n') {
                let line = frame.strip_suffix(b"\n");
                let bytes = line.unwrap_or(frame);
                if buffer.len().saturating_add(bytes.len()) > 65536 {
                    Err::<(), _>(anyhow::anyhow!("Scribe event exceeds limit"))?;
                }

                // Only a frame spanning transport chunks needs assembly.
                let chunk: RuntimeChunk = if line.is_some() && buffer.is_empty() {
                    serde_json::from_slice(bytes)
                } else {
                    buffer.extend_from_slice(bytes);
                    if line.is_none() {
                        continue;
                    }
                    serde_json::from_slice(&buffer)
                }
                .map_err(|_| anyhow::anyhow!("Invalid Scribe event"))?;
                buffer.clear();

                match chunk {
                    RuntimeChunk::Content { content } => { yield AgentChunk::Content(content); },
                    RuntimeChunk::Activity { content } => { crate::domain::agent_activity::AgentActivity::parse_live(&content)?; },
                    RuntimeChunk::Tool { content } => {
                        let progress = crate::domain::pengolo::OutputEvent { sequence: 1, kind: "tool".into(), content };
                        progress.validate_tool_progress()?;
                    },
                    RuntimeChunk::Completed { .. } => { completed = true; break; },
                    RuntimeChunk::Failed { .. } => {
                        Err::<(), _>(anyhow::anyhow!("Scribe generation failed"))?;
                    },
                }
            }
            if completed { break; }
        }
        if !completed {
            Err::<(), _>(anyhow::anyhow!("Scribe stream ended without completion"))?;
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_durable_evidence_pins_media_for_scribe() {
        let media = crate::application::ports::conversation_agent::AgentAttachment {
            kind: crate::application::ports::conversation_store::AttachmentKind::Image,
            url: "https://example.invalid/file".into(),
            media_type: "image/png".into(),
            sha256: "a".repeat(64),
        };
        let request = ScribeAgent::attachments(std::slice::from_ref(&media));
        assert_eq!(
            request,
            vec![json!({
                "kind":"image", "url":media.url, "media_type":"image/png",
                "trusted_storage":true, "sha256":media.sha256
            })]
        );
    }

    #[tokio::test]
    async fn private_routes_use_the_configured_prefix_without_chat_services()
    -> Result<()> {
        let app =
            axum::Router::new()
                .route(
                    "/runs/plugin-ontologies",
                    axum::routing::get(|| async {
                        axum::Json(json!({"packages": []}))
                    }),
                )
                .route(
                    "/runs/openai/accounts",
                    axum::routing::post(
                        |axum::Json(request): axum::Json<
                            serde_json::Value,
                        >| async {
                            axum::Json(request)
                        },
                    ),
                )
                .route(
                    "/runs/generations",
                    axum::routing::post(
                        |headers: axum::http::HeaderMap| async move {
                            if headers
                                .get("x-galadril-model-tenant")
                                .and_then(|v| v.to_str().ok()) ==
                                Some("tenant_a")
                            {
                                axum::http::StatusCode::ACCEPTED
                            } else {
                                axum::http::StatusCode::FORBIDDEN
                            }
                        },
                    ),
                )
                .route(
                    "/runs/documents/rank",
                    axum::routing::post(
                        |axum::Json(request): axum::Json<
                            serde_json::Value,
                        >| async {
                            axum::Json(request)
                        },
                    ),
                )
                .route(
                    "/runs/documents/parse",
                    axum::routing::post(|| async { "invalid json" }),
                )
                .route(
                    "/runs/documents/embed",
                    axum::routing::post(|| async {
                        axum::http::StatusCode::SERVICE_UNAVAILABLE
                    }),
                );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let config = ScribeRuntimeConfig {
            lexical_only: false,
            enabled: true,
            endpoint: format!("http://{}/runs/", listener.local_addr()?),
        };
        let (stop, stopped) = tokio::sync::oneshot::channel();
        let server = tokio::spawn(async move {
            axum::serve(listener, app)
                .with_graceful_shutdown(async {
                    drop(stopped.await);
                })
                .await
        });

        let agent =
            ScribeAgent::new(&config, Arc::new(Capabilities::default()))?;
        assert!(agent.plugin_ontologies().await?.is_empty());
        let request = json!({"request": "fixture"});
        assert_eq!(agent.chatgpt_operation(request.clone()).await?, request);
        agent
            .submit_generation("tenant_a", json!({"tenant":"untrusted"}))
            .await?;
        assert!(
            agent
                .submit_generation("tenant_b", json!({"tenant":"tenant_a"}))
                .await
                .is_err()
        );
        assert!(
            agent
                .submit_generation("tenant_a\n", json!({}))
                .await
                .is_err()
        );
        assert_eq!(
            agent.document_operation(crate::application::ports::conversation_agent::DocumentOperation::Rank, request.clone()).await?,
            request
        );

        use crate::application::ports::conversation_agent::DocumentOperation;
        for (operation, expected) in [
            (
                DocumentOperation::Parse,
                "Invalid document inference response",
            ),
            (DocumentOperation::Embed, "Document inference unavailable"),
        ] {
            let failure = agent
                .document_operation(operation, request.clone())
                .await
                .err()
                .context("Invalid Scribe response should be rejected")?;
            assert_eq!(failure.to_string(), expected);
        }

        stop.send(()).map_err(|()| {
            anyhow::anyhow!("Scribe test server stopped early")
        })?;
        server.await??;
        Ok(())
    }

    #[tokio::test]
    async fn disabling_chat_preserves_the_pipeline_runtime() -> Result<()> {
        struct Runtime;
        #[async_trait::async_trait]
        impl ConversationAgent for Runtime {
            async fn models(&self) -> Result<AgentModelCatalog> {
                Ok(AgentModelCatalog::default())
            }

            async fn start(
                &self,
                _request: AgentRequest<'_>,
            ) -> Result<AgentStream> {
                bail!("unused")
            }

            async fn validate_pipeline_capabilities(
                &self,
                _definition: &serde_json::Value,
            ) -> Result<()> {
                Ok(())
            }
        }
        let runtime: Arc<dyn ConversationAgent> = Arc::new(Runtime);
        let disabled = chat_agent(false, Arc::clone(&runtime));
        assert!(
            disabled
                .validate_pipeline_capabilities(&json!({}))
                .await
                .is_err()
        );
        runtime.validate_pipeline_capabilities(&json!({})).await?;
        assert!(Arc::ptr_eq(
            &chat_agent(true, Arc::clone(&runtime)),
            &runtime
        ));
        Ok(())
    }

    #[tokio::test]
    async fn plugin_validation_transport_requires_explicit_bounded_success()
    -> Result<()> {
        let app = axum::Router::new()
            .route(
                "/valid",
                axum::routing::post(|| async {
                    axum::Json(json!({"valid":true}))
                }),
            )
            .route(
                "/false",
                axum::routing::post(|| async {
                    axum::Json(json!({"valid":false}))
                }),
            )
            .route("/empty", axum::routing::post(|| async { "" }))
            .route(
                "/large",
                axum::routing::post(|| async { "x".repeat(4097) }),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let base = format!("http://{}", listener.local_addr()?);
        let server =
            tokio::spawn(async move { axum::serve(listener, app).await });
        let client = reqwest::Client::new();
        for path in ["valid", "false", "empty", "large"] {
            let response =
                client.post(format!("{base}/{path}")).send().await?;
            assert_eq!(
                read_validation_response(response).await.is_ok(),
                path == "valid"
            );
        }
        server.abort();
        match server.await {
            Err(error) if error.is_cancelled() => {},
            other => {
                other??;
            },
        }
        Ok(())
    }

    #[test]
    fn capabilities_private_contract_rejects_pipeline_only_entries()
    -> Result<()> {
        let pipeline = include_bytes!(
            "../../../../../platform/pipeline/src/galadril_pipeline/builtin_capabilities.json"
        );
        assert!(parse_scribe_catalog(pipeline).is_err());
        let valid = json!({"schema_version":1,"capabilities":[{"id":"survey.algorithm.timeline","plugin_id":"survey","plugin_version":"1.0.0","kind":"algorithm","targets":["scribe"],"name":"Timeline","description":"Analyze chronology","parameters_schema":{"type":"object"}}]});
        let catalog = parse_scribe_catalog(&serde_json::to_vec(&valid)?)?;
        assert_eq!(catalog.capabilities.len(), 1);
        Ok(())
    }

    #[tokio::test]
    async fn catalog_transport_bounds_and_validates_responses() -> Result<()> {
        let app = axum::Router::new().route(
            "/models",
            axum::routing::get(|| async {
                axum::Json(json!({
                    "default_model": "cloud",
                    "models": [{
                        "alias": "cloud", "provider": "openai", "model": "gpt-5.1",
                        "reasoning_efforts": ["low", "high"],
                        "default_reasoning_effort": "high",
                    }],
                }))
            }),
        )
        .route("/oversized", axum::routing::get(|| async { "x".repeat(65537) }))
        .route("/chunked", axum::routing::get(|| async {
            let chunks = futures::stream::iter([
                Ok::<_, std::convert::Infallible>("abc"),
                Ok("def"),
            ]);
            axum::body::Body::from_stream(chunks)
        }))
        .route("/chunked-budget", axum::routing::get(|| async {
            let chunks = futures::stream::iter([
                Ok::<_, std::convert::Infallible>("x".repeat(5_000)),
                Ok("y".repeat(4_000)),
            ]);
            axum::body::Body::from_stream(chunks)
        }))
        .route("/invalid", axum::routing::get(|| async { "private-provider-details" }))
        .route("/denied", axum::routing::get(|| async { axum::http::StatusCode::FORBIDDEN }));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}/models", listener.local_addr()?);
        let (stop_tx, stop_rx) = tokio::sync::oneshot::channel();
        let server = tokio::spawn(async move {
            axum::serve(listener, app)
                .with_graceful_shutdown(async move {
                    if stop_rx.await.is_err() {
                        tracing::debug!(
                            "catalog test shutdown sender dropped"
                        );
                    }
                })
                .await
        });
        let catalog = fetch_models(&reqwest::Client::new(), &endpoint).await?;
        assert_eq!(catalog.default_model.as_deref(), Some("cloud"));
        assert_eq!(catalog.models.len(), 1);
        assert!(catalog.models.first().is_some_and(|model| {
            model.provider == "openai" &&
                model.reasoning_efforts == ["low", "high"]
        }));
        let chunked = endpoint.replace("/models", "/chunked");
        let client = reqwest::Client::new();
        assert_eq!(fetch_catalog_body(&client, &chunked, 6).await?, b"abcdef");
        assert!(fetch_catalog_body(&client, &chunked, 5).await.is_err());
        let budget = endpoint.replace("/models", "/chunked-budget");
        let body = fetch_catalog_body(&client, &budget, 9_000).await?;
        assert_eq!(body.len(), 9_000);
        assert!(body.capacity() <= 9_000);
        assert!(fetch_catalog_body(&client, &budget, 8_999).await.is_err());
        for path in ["oversized", "invalid", "denied"] {
            let invalid = endpoint.replace("/models", &format!("/{path}"));
            let result = fetch_models(&reqwest::Client::new(), &invalid).await;
            assert!(result.is_err());
            assert!(
                !format!("{result:?}").contains("private-provider-details")
            );
        }
        stop_tx
            .send(())
            .map_err(|()| anyhow::anyhow!("shutdown failed"))?;
        server.await??;
        Ok(())
    }

    #[tokio::test]
    async fn interactive_progress_does_not_terminate_legacy_text_streams()
    -> Result<()> {
        let frames = [
            json!({"kind":"content","content":"Initial "}),
            json!({"kind":"activity","content":serde_json::to_string(&json!({"type":"phase","phase":"thinking","agent_id":null}))?}),
            json!({"kind":"tool","content":"search"}),
            json!({"kind":"content","content":"final"}),
            json!({"kind":"completed"}),
        ];
        let mut bytes = Vec::new();
        for frame in frames {
            serde_json::to_writer(&mut bytes, &frame)?;
            bytes.push(b'\n');
        }
        let input = [Ok(bytes)];
        let chunks = decode_stream(futures::stream::iter(input))
            .collect::<Vec<_>>()
            .await;
        assert_eq!(chunks.len(), 2);
        for chunk in chunks {
            assert!(chunk.is_ok());
        }
        Ok(())
    }

    #[tokio::test]
    async fn disabled_scribe_has_an_empty_catalog() -> Result<()> {
        let catalog = DisabledScribeAgent.models().await?;
        assert!(catalog.default_model.is_none());
        assert!(catalog.models.is_empty());
        Ok(())
    }

    #[tokio::test]
    async fn stream_decoder_handles_fragmentation_and_rejects_truncation()
    -> Result<()> {
        let parts = [
            b"{\"kind\":\"content\",\"content\":\"answer\"}\n{\"kind\":"
                .to_vec(),
            b"\"completed\"}\n".to_vec(),
        ];
        let stream = futures::stream::iter(parts.into_iter().map(Ok));
        let output = decode_stream(stream).collect::<Vec<_>>().await;
        assert_eq!(output.len(), 1);
        assert!(
            matches!(output.first(), Some(Ok(AgentChunk::Content(content))) if content == "answer")
        );
        let incomplete = futures::stream::iter([Ok(
            b"{\"kind\":\"content\",\"content\":\"answer\"}\n".to_vec(),
        )]);
        let output = decode_stream(incomplete).collect::<Vec<_>>().await;
        assert!(output.last().is_some_and(Result::is_err));
        let oversized = futures::stream::iter([
            Ok(vec![b'x'; 65_536]),
            Ok(b"x\n".to_vec()),
        ]);
        let output = decode_stream(oversized).collect::<Vec<_>>().await;
        assert!(output.first().is_some_and(Result::is_err));
        Ok(())
    }

    #[test]
    fn protocol_requires_explicit_terminal_success() -> Result<()> {
        let content: RuntimeChunk =
            serde_json::from_str(r#"{"kind":"content","content":"answer"}"#)?;
        assert!(matches!(content, RuntimeChunk::Content { .. }));
        let failed: RuntimeChunk =
            serde_json::from_str(r#"{"kind":"failed","content":"details"}"#)?;
        assert!(matches!(failed, RuntimeChunk::Failed { .. }));
        assert!(
            serde_json::from_str::<RuntimeChunk>(r#"{"kind":"reasoning"}"#)
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn configured_scribe_prefix_preserves_reserved_route_segments()
    -> Result<()> {
        assert_eq!(
            scribe_base_endpoint("https://scribe.example/models/runs/")?,
            "https://scribe.example/models/runs",
        );
        for invalid in [
            "https://user@scribe.example",
            "https://scribe.example?unexpected=value",
            "https://scribe.example#fragment",
            "file:///tmp/scribe",
        ] {
            assert!(scribe_base_endpoint(invalid).is_err());
        }
        Ok(())
    }
}
