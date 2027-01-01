//! Axum HTTP and WebSocket server for GraphQL.

use std::collections::{HashMap, HashSet};
use std::future::{Future, pending};
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use axum::extract::{DefaultBodyLimit, Extension, WebSocketUpgrade};
use axum::http::{HeaderMap, Request, StatusCode, header};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::Timelike as _;
use graphql_parser::query::{
    Definition, OperationDefinition, Selection, SelectionSet, parse_query,
};
use juniper::http::{GraphQLBatchRequest, GraphQLRequest};
use juniper_axum::extract::JuniperRequest;
use juniper_axum::response::JuniperResponse;
use juniper_axum::subscriptions;
use juniper_graphql_ws::ConnectionConfig;
use opentelemetry::metrics::{Counter, Histogram};
use opentelemetry::propagation::Extractor;
use opentelemetry::trace::TraceContextExt as _;
use opentelemetry::{KeyValue, global};
use tokio::sync::watch;
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;

use crate::adapters::inbound::graphql::auth::Claims;
use crate::adapters::inbound::graphql::context::{
    AppContext, remaining_authentication,
};
use crate::adapters::inbound::graphql::schema::{AppSchema, create_schema};
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::control_plane::ControlPlaneService;
use crate::application::usecases::conversations::ConversationService;
use crate::application::usecases::explore::ExploreService;
use crate::application::usecases::iam_admin::IamAdminService;
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::pipelines::PipelineService;
use crate::application::usecases::search::SearchService;
use crate::application::usecases::uploads::UploadService;
use crate::config::ServerConfig;

#[derive(Clone, Copy)]
struct GraphqlLimits {
    max_body_bytes: usize,
    max_depth: usize,
}

/// Carries the listener's shutdown signal into detached WebSocket upgrades.
///
/// The listener closes the channel to request cancellation. Upgrades own and
/// drop their protocol futures independently of the HTTP listener's join.
#[derive(Clone)]
pub(crate) struct WebSocketShutdown(watch::Receiver<()>);

impl From<watch::Receiver<()>> for WebSocketShutdown {
    fn from(signal: watch::Receiver<()>) -> Self {
        Self(signal)
    }
}

impl WebSocketShutdown {
    /// Reports whether the host has closed the listener shutdown channel.
    pub(crate) fn is_stopping(&self) -> bool {
        self.0.has_changed().is_err()
    }
}

struct HttpMetrics {
    requests: Counter<u64>,
    duration: Histogram<f64>,
}

static HTTP_METRICS: OnceLock<HttpMetrics> = OnceLock::new();

/// Immutable service graph shared by every GraphQL request.
pub struct GatewayServices {
    pub(crate) acquisition:
        Arc<crate::application::usecases::source_worker::Acquisition>,
    pub(crate) sources:
        Arc<crate::application::usecases::sources::SourceService>,
    pub(crate) ingestion_key: Option<ring::hmac::Key>,
    pub(crate) vault: Arc<crate::application::usecases::vault::Vault>,
    pub gol: Arc<crate::application::usecases::gol::GolService>,
    pub authorization:
        Arc<dyn crate::application::usecases::authorization::Authorization>,
    pub extension:
        Arc<crate::application::ports::extension::ExtensionServices>,
    pub chat_tools: Arc<crate::application::usecases::chat_tools::ChatTools>,
    pub identity: Arc<IdentityService>,
    pub iam_admin: Arc<IamAdminService>,
    pub sso_admin:
        Option<Arc<crate::application::usecases::sso_admin::SsoAdminService>>,
    pub provisioning_key: Option<secrecy::SecretString>,
    pub local_provisioning: bool,
    pub explore: Arc<ExploreService>,
    pub search: Arc<SearchService>,
    pub control_plane: Arc<ControlPlaneService>,
    pub conversations: Arc<ConversationService>,
    pub pengolo: Arc<crate::application::usecases::pengolo::PengoloService>,
    pub(crate) instances:
        Arc<crate::application::usecases::instances::InstanceService>,
    pub pipelines: Arc<PipelineService>,
    pub uploads: Arc<UploadService>,
}

/// Lazily initializes process-wide HTTP metric instruments once.
fn http_metrics() -> &'static HttpMetrics {
    HTTP_METRICS.get_or_init(|| {
        let meter = global::meter("galadril.gateway.http");
        HttpMetrics {
            requests: meter
                .u64_counter("http.server.request.count")
                .with_description("number of inbound http requests")
                .build(),
            duration: meter
                .f64_histogram("http.server.request.duration")
                .with_description("inbound http request duration")
                .with_unit("s")
                .build(),
        }
    })
}

/// Bootstraps the Axum router with pure GraphQL endpoints.
pub fn create_router(
    services: Arc<GatewayServices>,
    server: &ServerConfig,
) -> Router {
    // Register instruments during bootstrap so requests never pay setup costs.
    http_metrics();
    let schema = Arc::new(create_schema());

    Router::new()
        .route(
            "/internal/gol/runtime",
            post(crate::adapters::inbound::gol::open),
        )
        .route(
            "/internal/gol/effect",
            post(crate::adapters::inbound::gol::effect),
        )
        .route(
            crate::adapters::inbound::gol::ATTACHMENT_RECEIVER_PATH,
            post(crate::adapters::inbound::gol::attachment_receiver),
        )
        .route(
            crate::adapters::inbound::gol::DOCUMENT_RECEIVER_PATH,
            post(crate::adapters::inbound::gol::document_receiver),
        )
        .route(
            "/internal/chat/tools",
            post(crate::adapters::inbound::chat_tools::invoke),
        )
        .route(
            "/internal/document-compiler/authorize",
            post(crate::adapters::inbound::document_compiler::authorize),
        )
        .route(
            "/internal/mcp/tools",
            post(crate::adapters::inbound::mcp_tools::invoke),
        )
        .route(
            "/internal/mcp/delegated",
            post(crate::adapters::inbound::mcp_tools::delegated),
        )
        .route(
            "/internal/chat/events",
            post(crate::adapters::inbound::pengolo::events),
        )
        .layer(Extension(Arc::clone(&services.pengolo)))
        .layer(Extension(Arc::clone(&services.chat_tools)))
        .route("/healthz", get(|| async { StatusCode::OK }))
        .route(
            "/internal/extensions/v1/ingestion",
            post(crate::adapters::inbound::extension::ingest),
        )
        .route(
            "/internal/extensions/v1/credential",
            post(
                crate::adapters::inbound::extension::credential::authenticate,
            ),
        )
        .route(
            "/internal/extensions/v1/authorize",
            post(crate::adapters::inbound::extension::authorize),
        )
        .route(
            "/provisioning/organizations",
            post(crate::adapters::inbound::sso::provision),
        )
        .route(
            "/provisioning/local-organizations",
            post(crate::adapters::inbound::sso::provision_local),
        )
        .route(
            crate::domain::redaction::NATIVE_REDACTION_PATH,
            post(pengolo_redact),
        )
        .route("/pengolo/files/{id}", get(pengolo_file))
        .route(super::models::CREDENTIALS, post(super::models::owner))
        .route(super::permit::PATH, post(super::permit::issue))
        .route(super::acquisition::POLL, post(super::acquisition::poll))
        .route(
            super::acquisition::FINISH,
            post(super::acquisition::finish)
                .layer(DefaultBodyLimit::max(8_388_608)),
        )
        .route(super::models::EXECUTE, post(super::models::inference))
        .route(super::models::RESOLVE, post(super::models::inference))
        .route(super::plugin_vault::PATH, post(super::plugin_vault::owner))
        .route("/graphql", post(graphql_handler))
        .route("/graphql", get(graphql_ws))
        .layer(Extension(schema))
        .layer(Extension(services))
        .layer(middleware::from_fn(enforce_content_length))
        .layer(Extension(GraphqlLimits {
            max_body_bytes: server.max_body_bytes,
            max_depth: server.max_graphql_depth,
        }))
        .layer(DefaultBodyLimit::max(server.max_body_bytes))
        .layer(middleware::from_fn(trace_context))
}

fn request_body_limit(
    limits: GraphqlLimits,
    request: &Request<axum::body::Body>,
) -> usize {
    if request.method() != axum::http::Method::POST {
        return limits.max_body_bytes;
    }
    match request.uri().path() {
        super::permit::PATH => 16 * 1024,
        super::acquisition::POLL => 4096,
        super::acquisition::FINISH => 8_388_608,
        super::models::EXECUTE => super::models::MAX_BYTES,
        super::models::CREDENTIALS | super::plugin_vault::PATH => {
            super::plugin_vault::MAX_BYTES
        },
        crate::domain::redaction::NATIVE_REDACTION_PATH => {
            crate::domain::redaction::MAX_WIRE_BYTES
        },
        "/internal/chat/tools" => {
            crate::domain::pengolo::MAX_REPORT_REQUEST_BYTES
        },
        "/internal/mcp/tools" | "/internal/mcp/delegated" => {
            crate::domain::pengolo::MAX_INTERNAL_CHAT_TOOL_BYTES
        },
        "/internal/chat/events" => {
            crate::domain::pengolo::MAX_INTERNAL_CHAT_EVENT_BYTES
        },
        _ => limits.max_body_bytes,
    }
}

/// Rejects declared oversized bodies before allocating a JSON buffer.
async fn enforce_content_length(
    Extension(limits): Extension<GraphqlLimits>,
    request: Request<axum::body::Body>,
    next: Next,
) -> Response {
    let maximum = request_body_limit(limits, &request);
    crate::adapters::inbound::gol::enforce_content_length(
        request, next, maximum,
    )
    .await
}

struct HeaderExtractor<'a>(&'a HeaderMap);

impl Extractor for HeaderExtractor<'_> {
    /// Returns one valid UTF-8 propagation header.
    fn get(&self, key: &str) -> Option<&str> {
        self.0.get(key).and_then(|value| value.to_str().ok())
    }

    /// Returns every header name visible to the OTLP propagator.
    fn keys(&self) -> Vec<&str> {
        self.0.keys().map(axum::http::HeaderName::as_str).collect()
    }
}

/// Extracts distributed trace context and records request latency and status.
async fn trace_context(
    request: Request<axum::body::Body>,
    next: Next,
) -> Response {
    let started_at = Instant::now();
    let parent = global::get_text_map_propagator(|propagator| {
        propagator.extract(&HeaderExtractor(request.headers()))
    });
    let span = tracing::info_span!(
        "http.server.request",
        otel.kind = "server",
        http.request.method = %request.method(),
        url.path = %request.uri().path(),
        http.response.status_code = tracing::field::Empty,
    );
    if let Err(error) = span.set_parent(parent) {
        tracing::warn!(
            event.name = "trace.parent.rejected",
            error = %error,
            "incoming trace parent rejected"
        );
    }

    let response = next.run(request).instrument(span.clone()).await;
    let status_code = i64::from(response.status().as_u16());
    span.record("http.response.status_code", status_code);
    let attributes = [KeyValue::new("http.response.status_code", status_code)];
    let metrics = http_metrics();
    metrics.requests.add(1, &attributes);
    metrics
        .duration
        .record(started_at.elapsed().as_secs_f64(), &attributes);
    response
}

/// Decode JSON numbers before Juniper's untagged batch deserializer. With
/// arbitrary-precision JSON enabled, direct deserialization otherwise exposes
/// decimal variables as internal number maps instead of GraphQL floats.
async fn graphql_request(
    request: Request<axum::body::Body>,
) -> Result<GraphQLBatchRequest, StatusCode> {
    use axum::extract::FromRequest as _;

    if request
        .headers()
        .get(header::CONTENT_TYPE)
        .is_some_and(|value| value.as_bytes().starts_with(b"application/json"))
    {
        let Json(value) =
            Json::<serde_json::Value>::from_request(request, &())
                .await
                .map_err(|_| StatusCode::BAD_REQUEST)?;
        return serde_json::from_value(value)
            .map_err(|_| StatusCode::BAD_REQUEST);
    }
    let JuniperRequest(req) = JuniperRequest::from_request(request, &())
        .await
        .map_err(|response| response.status())?;
    Ok(req)
}

/// Handles standard incoming GraphQL queries and mutations.
async fn graphql_handler(
    Extension(schema): Extension<Arc<AppSchema>>,
    Extension(services): Extension<Arc<GatewayServices>>,
    Extension(limits): Extension<GraphqlLimits>,
    claims: Claims,
    request: Request<axum::body::Body>,
) -> Response {
    let req = match graphql_request(request).await {
        Ok(req) => req,
        Err(status) => return status.into_response(),
    };
    if let Err(message) = validate_request_depth(&req, limits.max_depth) {
        return (
            StatusCode::BAD_REQUEST,
            Json(serde_json::json!({"errors": [{"message": message}]})),
        )
            .into_response();
    }
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    let context = request_context(&services, claims);
    if context.verify_authentication().is_err() {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    let mutates = request_mutates(&req);
    let response = req.execute(&*schema, &context).await;
    if mutates {
        services.pengolo.invalidate_identity();
    }
    let mut response = JuniperResponse(response).into_response();
    response.headers_mut().insert(
        header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("no-store"),
    );
    response
}

pub(super) fn request_context(
    services: &GatewayServices,
    claims: Claims,
) -> AppContext {
    let request_id = uuid::Uuid::new_v4().simple().to_string();
    let authz_context =
        policy_context(&claims, request_id, current_trace_id());
    AppContext {
        sources: Arc::clone(&services.sources),
        gol: Arc::clone(&services.gol),
        extension: Arc::clone(&services.extension),
        user_id: claims.sub,
        tenant_id: claims.tenant_id,
        authn_issuer: claims.iss,
        authn_expires_at: claims.exp,
        authz_context,
        control_plane: Arc::clone(&services.control_plane),
        conversations: Arc::clone(&services.conversations),
        pengolo: Arc::clone(&services.pengolo),
        instances: Arc::clone(&services.instances),
        pipelines: Arc::clone(&services.pipelines),
        identity: Arc::clone(&services.identity),
        iam_admin: Arc::clone(&services.iam_admin),
        sso_admin: services.sso_admin.clone(),
        explore: Arc::clone(&services.explore),
        search: Arc::clone(&services.search),
        uploads: Arc::clone(&services.uploads),
    }
}

fn request_mutates(request: &GraphQLBatchRequest) -> bool {
    let selected = |request: &GraphQLRequest| {
        parse_query::<&str>(&request.query).is_ok_and(|document| document.definitions.iter().any(|definition| {
            matches!(definition, Definition::Operation(OperationDefinition::Mutation(operation)) if request.operation_name.as_deref().is_none_or(|name| operation.name == Some(name)))
        }))
    };
    match request {
        GraphQLBatchRequest::Single(request) => selected(request),
        GraphQLBatchRequest::Batch(requests) => requests.iter().any(selected),
    }
}

#[derive(serde::Deserialize)]
struct FileParameters {
    session: Option<String>,
    #[serde(default)]
    preview: bool,
}

/// Native PDF viewers supply their own sandbox and reject inherited loading
/// restrictions.
fn file_content_security_policy(mime: &str) -> &'static str {
    if mime == "application/pdf" {
        "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
    } else {
        "default-src 'none'; frame-ancestors 'self'; sandbox"
    }
}

/// Private originals bypass chat persistence, indexing, model providers and
/// object storage.
async fn pengolo_redact(
    Extension(services): Extension<Arc<GatewayServices>>,
    claims: Claims,
    request: Request<axum::body::Body>,
) -> Response {
    static ADMISSION: tokio::sync::Semaphore =
        tokio::sync::Semaphore::const_new(2);
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    if !request
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.split(';').next())
        .is_some_and(|value| {
            value.trim().eq_ignore_ascii_case("application/json")
        })
    {
        return StatusCode::UNSUPPORTED_MEDIA_TYPE.into_response();
    }
    let Ok(_permit) = ADMISSION.try_acquire() else {
        return StatusCode::TOO_MANY_REQUESTS.into_response();
    };
    let body = match tokio::time::timeout(
        std::time::Duration::from_secs(30),
        axum::body::to_bytes(
            request.into_body(),
            crate::domain::redaction::MAX_WIRE_BYTES,
        ),
    )
    .await
    {
        Ok(Ok(body)) => body,
        Ok(Err(_)) => return StatusCode::PAYLOAD_TOO_LARGE.into_response(),
        Err(_) => return StatusCode::REQUEST_TIMEOUT.into_response(),
    };
    let input = match serde_json::from_slice::<
        crate::domain::redaction::RedactionInput,
    >(&body)
    {
        Ok(input) => input,
        Err(_) => {
            return (StatusCode::BAD_REQUEST, "Invalid redaction request")
                .into_response();
        },
    };
    drop(body);
    let context = policy_context(
        &claims,
        uuid::Uuid::new_v4().simple().to_string(),
        current_trace_id(),
    );
    let actor = crate::application::usecases::pengolo::Principal {
        tenant: &claims.tenant_id,
        user: &claims.sub,
        context: &context,
    };
    match services.pengolo.native_redaction(&actor, input).await {
        Ok(result) => (
            [
                (header::CACHE_CONTROL, "private, no-store, max-age=0"),
                (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            ],
            Json(result),
        )
            .into_response(),
        Err(_) => {
            tracing::warn!(event.name = "pengolo.redaction.refused");
            (
                StatusCode::UNPROCESSABLE_ENTITY,
                "Document redaction unavailable or refused",
            )
                .into_response()
        },
    }
}

/// Browser downloads recheck live permissions instead of exposing bearer S3
/// URLs.
async fn pengolo_file(
    Extension(services): Extension<Arc<GatewayServices>>,
    claims: Claims,
    axum::extract::Path(id): axum::extract::Path<String>,
    axum::extract::Query(parameters): axum::extract::Query<FileParameters>,
) -> Response {
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    let context = policy_context(
        &claims,
        uuid::Uuid::new_v4().simple().to_string(),
        current_trace_id(),
    );
    let actor = crate::application::usecases::pengolo::Principal {
        tenant: &claims.tenant_id,
        user: &claims.sub,
        context: &context,
    };
    match services
        .pengolo
        .file_content(&actor, &id, parameters.session.as_deref())
        .await
    {
        Ok((file, chunks)) => {
            let disposition = if parameters.preview {
                "inline"
            } else {
                "attachment"
            };
            let name = file
                .data
                .get("name")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("document");
            let mime = file
                .data
                .get("mime")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("application/octet-stream");
            let mut response =
                axum::body::Body::from_stream(chunks).into_response();
            let headers = response.headers_mut();
            let content_type = match axum::http::HeaderValue::from_str(mime) {
                Ok(value) => value,
                Err(_) => {
                    return StatusCode::INTERNAL_SERVER_ERROR.into_response();
                },
            };
            let content_disposition = match axum::http::HeaderValue::from_str(
                &format!(
                    "{disposition}; filename*=UTF-8''{}",
                    urlencoding::encode(name)
                ),
            ) {
                Ok(value) => value,
                Err(_) => {
                    return StatusCode::INTERNAL_SERVER_ERROR.into_response();
                },
            };
            headers.insert(header::CONTENT_TYPE, content_type);
            headers.insert(header::CONTENT_DISPOSITION, content_disposition);
            if parameters.preview && mime == "application/pdf" {
                headers.insert(
                    header::X_FRAME_OPTIONS,
                    axum::http::HeaderValue::from_static("SAMEORIGIN"),
                );
            }
            headers.insert(
                header::CACHE_CONTROL,
                axum::http::HeaderValue::from_static("no-store"),
            );
            headers.insert(
                header::X_CONTENT_TYPE_OPTIONS,
                axum::http::HeaderValue::from_static("nosniff"),
            );
            headers.insert(
                "content-security-policy",
                axum::http::HeaderValue::from_static(
                    file_content_security_policy(mime),
                ),
            );
            response
        },
        Err(_) => {
            tracing::warn!(event.name = "pengolo.download.refused");
            StatusCode::NOT_FOUND.into_response()
        },
    }
}

/// Rechecks revocable account and passkey state after Envoy validates the JWT.
pub(super) async fn validate_session(
    services: &GatewayServices,
    claims: &Claims,
) -> Result<(), StatusCode> {
    let Some(service) = &services.sso_admin else {
        return Ok(());
    };
    match service
        .validate_session(
            &claims.tenant_id,
            &claims.sub,
            claims.acr.as_deref(),
            claims.mfa_generation,
        )
        .await
    {
        Ok(true) => Ok(()),
        Ok(false) => {
            tracing::warn!(
                event.name = "authentication.session.revoked",
                "authenticated session rejected"
            );
            Err(StatusCode::UNAUTHORIZED)
        },
        Err(error) => {
            tracing::error!(event.name = "authentication.session.unavailable", error = %error, "session validation unavailable");
            Err(StatusCode::SERVICE_UNAVAILABLE)
        },
    }
}

/// Rejects deeply nested operations before resolver execution.
fn validate_request_depth(
    request: &GraphQLBatchRequest,
    max_depth: usize,
) -> Result<(), String> {
    match request {
        GraphQLBatchRequest::Single(request) => {
            validate_operation_depth(request, max_depth)
        },
        GraphQLBatchRequest::Batch(requests) => {
            requests.iter().try_for_each(|request| {
                validate_operation_depth(request, max_depth)
            })
        },
    }
}

/// Expands fragments so aliases cannot bypass the configured depth boundary.
fn validate_operation_depth(
    request: &GraphQLRequest,
    max_depth: usize,
) -> Result<(), String> {
    let document = parse_query::<&str>(&request.query)
        .map_err(|error| format!("Invalid GraphQL document: {error}"))?;
    let fragments = document
        .definitions
        .iter()
        .filter_map(|definition| match definition {
            Definition::Fragment(fragment) => {
                Some((fragment.name, &fragment.selection_set))
            },
            Definition::Operation(_) => None,
        })
        .collect::<HashMap<_, _>>();
    let mut visiting = HashSet::new();
    for definition in &document.definitions {
        if let Definition::Operation(operation) = definition {
            let selections = match operation {
                OperationDefinition::SelectionSet(selection_set) => {
                    selection_set
                },
                OperationDefinition::Query(operation) => {
                    &operation.selection_set
                },
                OperationDefinition::Mutation(operation) => {
                    &operation.selection_set
                },
                OperationDefinition::Subscription(operation) => {
                    &operation.selection_set
                },
            };
            validate_selection_depth(
                selections,
                &fragments,
                &mut visiting,
                1,
                max_depth,
            )?;
        }
    }
    Ok(())
}

/// Traverses one bounded selection tree without executing any resolver.
fn validate_selection_depth<'a>(
    selections: &'a SelectionSet<'a, &'a str>,
    fragments: &HashMap<&'a str, &'a SelectionSet<'a, &'a str>>,
    visiting: &mut HashSet<&'a str>,
    depth: usize,
    max_depth: usize,
) -> Result<(), String> {
    if depth > max_depth {
        return Err(format!(
            "GraphQL selection depth exceeds the configured limit of {max_depth}"
        ));
    }
    for selection in &selections.items {
        match selection {
            Selection::Field(field) => {
                if !field.selection_set.items.is_empty() {
                    validate_selection_depth(
                        &field.selection_set,
                        fragments,
                        visiting,
                        depth + 1,
                        max_depth,
                    )?;
                }
            },
            Selection::InlineFragment(fragment) => {
                validate_selection_depth(
                    &fragment.selection_set,
                    fragments,
                    visiting,
                    depth,
                    max_depth,
                )?;
            },
            Selection::FragmentSpread(spread) => {
                let name = spread.fragment_name;
                if !visiting.insert(name) {
                    return Err(format!(
                        "GraphQL fragment cycle detected at '{name}'"
                    ));
                }
                if let Some(fragment) = fragments.get(name) {
                    validate_selection_depth(
                        fragment, fragments, visiting, depth, max_depth,
                    )?;
                }
                visiting.remove(name);
            },
        }
    }
    Ok(())
}

/// Binds browser negotiation to the protocol Juniper decodes and bounds input
/// frames.
fn configured_websocket(
    ws: WebSocketUpgrade,
    limits: GraphqlLimits,
) -> WebSocketUpgrade {
    ws.protocols(["graphql-transport-ws", "graphql-ws"])
        .max_message_size(limits.max_body_bytes)
        .max_frame_size(limits.max_body_bytes)
}

async fn graphql_ws(
    Extension(schema): Extension<Arc<AppSchema>>,
    Extension(services): Extension<Arc<GatewayServices>>,
    Extension(limits): Extension<GraphqlLimits>,
    shutdown: Option<Extension<WebSocketShutdown>>,
    claims: Claims,
    ws: WebSocketUpgrade,
) -> Response {
    let shutdown = shutdown.map(|Extension(shutdown)| shutdown);
    let deadline = match admit_websocket(
        shutdown.as_ref(),
        claims.exp,
        validate_session(&services, &claims),
    )
    .await
    {
        Ok(deadline) => deadline,
        Err(status) => return status.into_response(),
    };
    let context = request_context(&services, claims);
    configured_websocket(ws, limits)
        .on_upgrade(move |socket| async move {
            let config = websocket_connection_config(context);
            let connection = subscriptions::serve_ws(socket, schema, config);
            if serve_websocket_until(connection, deadline, shutdown).await ==
                WebSocketEnd::Expired
            {
                tracing::info!(
                    event.name = "authentication.websocket.expired",
                    "closing expired authenticated connection"
                );
            }
        })
        .into_response()
}

/// Admits an upgrade only while the host and the session both accept it.
async fn admit_websocket(
    shutdown: Option<&WebSocketShutdown>,
    expires_at: usize,
    validate: impl Future<Output = Result<(), StatusCode>>,
) -> Result<tokio::time::Instant, StatusCode> {
    let is_stopping = || shutdown.is_some_and(WebSocketShutdown::is_stopping);
    if is_stopping() {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    validate.await?;
    if is_stopping() {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    let monotonic_now = tokio::time::Instant::now();
    let epoch_now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    websocket_deadline(expires_at, epoch_now, monotonic_now).map_err(|error| {
        tracing::warn!(event.name = "authentication.websocket.rejected", reason = %error,
            "refusing connection with expired or unrepresentable authentication");
        StatusCode::UNAUTHORIZED
    })
}

/// Prevents an extreme JWT expiry from overflowing the runtime timer.
fn websocket_deadline(
    expires_at: usize,
    epoch_now: Duration,
    monotonic_now: tokio::time::Instant,
) -> anyhow::Result<tokio::time::Instant> {
    let remaining = remaining_authentication(expires_at, epoch_now)?;
    monotonic_now.checked_add(remaining).ok_or_else(|| {
        anyhow::anyhow!("Unrepresentable authentication deadline")
    })
}

fn websocket_connection_config<C>(context: C) -> ConnectionConfig<C> {
    ConnectionConfig::new(context).with_max_in_flight_operations(16)
}

#[derive(Debug, PartialEq, Eq)]
enum WebSocketEnd {
    PeerClosed,
    Expired,
    HostShutdown,
}

async fn listener_stopping(shutdown: Option<WebSocketShutdown>) {
    let Some(WebSocketShutdown(mut signal)) = shutdown else {
        return pending().await;
    };
    while signal.changed().await.is_ok() {}
}

/// Stops polling the protocol before any ready message on expiry or shutdown.
async fn serve_websocket_until(
    connection: impl Future<Output = ()>,
    deadline: tokio::time::Instant,
    shutdown: Option<WebSocketShutdown>,
) -> WebSocketEnd {
    if deadline <= tokio::time::Instant::now() {
        return WebSocketEnd::Expired;
    }
    tokio::select! {
        biased;
        () = listener_stopping(shutdown) => WebSocketEnd::HostShutdown,
        () = tokio::time::sleep_until(deadline) => WebSocketEnd::Expired,
        () = connection => WebSocketEnd::PeerClosed,
    }
}

/// Builds trusted Cedar context only from verified claims and runtime facts.
fn policy_context(
    claims: &Claims,
    request_id: String,
    trace_id: Option<String>,
) -> QueryContext {
    QueryContext {
        role: claims.role.clone(),
        region: claims.region.clone(),
        internal_device: claims.device_trust.as_deref() == Some("internal"),
        hour_utc: i64::from(chrono::Utc::now().hour()),
        request_id,
        trace_id,
        ..QueryContext::default()
    }
}

/// Returns the active valid OTLP trace identifier when present.
pub(crate) fn current_trace_id() -> Option<String> {
    let context = tracing::Span::current().context();
    let span = context.span();
    let span_context = span.span_context();
    span_context
        .is_valid()
        .then(|| span_context.trace_id().to_string())
}

#[cfg(test)]
mod tests {
    #[test]
    fn native_redaction_body_limit_does_not_expand_graphql_or_other_file_routes()
    -> anyhow::Result<()> {
        let limits = GraphqlLimits {
            max_body_bytes: 1024,
            max_depth: 8,
        };
        for (method, path, expected) in [
            (
                "POST",
                crate::domain::redaction::NATIVE_REDACTION_PATH,
                crate::domain::redaction::MAX_WIRE_BYTES,
            ),
            ("GET", crate::domain::redaction::NATIVE_REDACTION_PATH, 1024),
            ("POST", "/internal/chat/tools", 1_589_248),
            ("POST", "/internal/mcp/tools", 1_048_576),
            ("POST", "/internal/mcp/delegated", 1_048_576),
            ("POST", "/internal/chat/events", 524_288),
            ("GET", "/internal/chat/tools", 1024),
            ("POST", "/graphql", 1024),
            ("POST", "/pengolo/files/other", 1024),
        ] {
            let request = Request::builder()
                .method(method)
                .uri(path)
                .body(axum::body::Body::empty())?;
            assert_eq!(request_body_limit(limits, &request), expected);
        }
        Ok(())
    }

    #[tokio::test]
    async fn internal_json_body_limits_are_independent_of_public_graphql()
    -> anyhow::Result<()> {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let handler = || async { StatusCode::NO_CONTENT };
        let router = Router::new()
            .route(
                "/internal/chat/tools",
                post(|Json(_payload): Json<serde_json::Value>| async {
                    StatusCode::NO_CONTENT
                }),
            )
            .route(
                "/internal/chat/events",
                post(|Json(_payload): Json<serde_json::Value>| async {
                    StatusCode::NO_CONTENT
                }),
            )
            .route("/graphql", post(handler))
            .layer(middleware::from_fn(enforce_content_length))
            .layer(Extension(GraphqlLimits {
                max_body_bytes: 1024,
                max_depth: 8,
            }))
            .layer(DefaultBodyLimit::max(1024));
        let server =
            tokio::spawn(async move { axum::serve(listener, router).await });
        let result = async {
            let client = reqwest::Client::new();
            for (path, bytes, expected) in [
                ("/internal/chat/tools", 8192, StatusCode::NO_CONTENT),
                ("/internal/chat/tools", 1_572_864, StatusCode::NO_CONTENT),
                ("/internal/chat/events", 8192, StatusCode::NO_CONTENT),
                ("/graphql", 8192, StatusCode::PAYLOAD_TOO_LARGE),
                (
                    "/internal/chat/tools",
                    1_589_249,
                    StatusCode::PAYLOAD_TOO_LARGE,
                ),
            ] {
                let response = client
                    .post(format!("http://{address}{path}"))
                    .json(&serde_json::json!({"value":"x".repeat(bytes)}))
                    .send()
                    .await?;
                assert_eq!(response.status(), expected, "{path}");
            }
            for (bytes, expected) in [
                (8192, StatusCode::NO_CONTENT),
                (1_572_864, StatusCode::NO_CONTENT),
                (1_589_249, StatusCode::PAYLOAD_TOO_LARGE),
            ] {
                let data = serde_json::to_vec(
                    &serde_json::json!({"value":"x".repeat(bytes)}),
                )?;
                let stream =
                    futures::stream::iter([Ok::<_, std::io::Error>(data)]);
                let request = client
                    .post(format!("http://{address}/internal/chat/tools"))
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(reqwest::Body::wrap_stream(stream))
                    .build()?;
                assert!(
                    request.headers().get(header::CONTENT_LENGTH).is_none()
                );
                assert_eq!(client.execute(request).await?.status(), expected);
            }
            Ok(())
        }
        .await;
        server.abort();
        match server.await {
            Ok(result) => result?,
            Err(error) if error.is_cancelled() => {},
            Err(error) => return Err(error.into()),
        }
        result
    }

    #[tokio::test]
    async fn graphql_websocket_negotiates_the_requested_transport_protocol()
    -> anyhow::Result<()> {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let address = listener.local_addr()?;
        let router = Router::new().route(
            "/graphql",
            get(|ws: WebSocketUpgrade| async move {
                configured_websocket(
                    ws,
                    GraphqlLimits {
                        max_body_bytes: 4096,
                        max_depth: 8,
                    },
                )
                .on_upgrade(|_socket| async {})
            }),
        );
        let server =
            tokio::spawn(async move { axum::serve(listener, router).await });
        let response = reqwest::Client::new()
            .get(format!("http://{address}/graphql"))
            .header("Connection", "Upgrade")
            .header("Upgrade", "websocket")
            .header("Sec-WebSocket-Version", "13")
            .header("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ==")
            .header("Sec-WebSocket-Protocol", "graphql-transport-ws")
            .send()
            .await?;
        server.abort();
        match server.await {
            Ok(result) => result?,
            Err(error) if error.is_cancelled() => {},
            Err(error) => return Err(error.into()),
        }
        assert_eq!(response.status(), StatusCode::SWITCHING_PROTOCOLS);
        assert_eq!(
            response
                .headers()
                .get("sec-websocket-protocol")
                .and_then(|value| value.to_str().ok()),
            Some("graphql-transport-ws")
        );
        Ok(())
    }

    #[test]
    fn pdf_preview_policy_allows_the_native_viewer_without_relaxing_text() {
        let pdf = file_content_security_policy("application/pdf");
        assert!(
            !pdf.split(';')
                .any(|directive| directive.trim() == "sandbox")
        );
        assert!(pdf.contains("frame-ancestors 'self'"));
        assert!(!pdf.contains("default-src 'none'"));
        for mime in ["text/plain", "text/csv", "image/png", "text/html"] {
            assert!(
                file_content_security_policy(mime)
                    .split(';')
                    .any(|directive| directive.trim() == "sandbox")
            );
        }
    }

    #[test]
    fn graphql_fragments_do_not_artificially_increase_field_depth() {
        let request = GraphQLBatchRequest::Single(GraphQLRequest::new("query { ontologies { ...A } } fragment A on Ontology { ... on Ontology { ...B } } fragment B on Ontology { ontologyId }".into(), None, None));
        assert!(validate_request_depth(&request, 2).is_ok());
    }

    #[tokio::test]
    async fn document_similarity_variables_remain_floats() -> anyhow::Result<()>
    {
        let request = Request::post("/graphql")
            .header(header::CONTENT_TYPE, "application/json; charset=utf-8")
            .body(axum::body::Body::from(
                r#"{"query":"query Search { __typename }","variables":{"input":{"minSimilarity":-1.0}}}"#,
            ))?;
        let Ok(GraphQLBatchRequest::Single(query)) =
            graphql_request(request).await
        else {
            anyhow::bail!("Document search request rejected");
        };
        let expected = juniper::InputValue::scalar(-1.0_f64);
        let variables = query.variables();
        let input = variables
            .get("input")
            .and_then(juniper::InputValue::to_object_value)
            .ok_or_else(|| anyhow::anyhow!("Missing input"))?;
        assert_eq!(input.get("minSimilarity").copied(), Some(&expected));
        Ok(())
    }
    #[test]
    fn identity_invalidation_only_tracks_the_selected_mutation() {
        use juniper::http::{GraphQLBatchRequest, GraphQLRequest};
        let query = GraphQLBatchRequest::Single(GraphQLRequest::new(
            "query Read { __typename } mutation Write { __typename }".into(),
            Some("Read".into()),
            None,
        ));
        assert!(!super::request_mutates(&query));
        let mutation = GraphQLBatchRequest::Single(GraphQLRequest::new(
            "query Read { __typename } mutation Write { __typename }".into(),
            Some("Write".into()),
            None,
        ));
        assert!(super::request_mutates(&mutation));
    }
    use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
    use juniper::http::{GraphQLBatchRequest, GraphQLRequest};
    use opentelemetry_sdk::propagation::TraceContextPropagator;

    use super::*;

    #[test]
    fn websocket_deadline_closes_expired_identities() -> anyhow::Result<()> {
        let now = tokio::time::Instant::now();
        assert!(
            websocket_deadline(99, Duration::from_secs(100), now).is_err()
        );
        assert!(
            websocket_deadline(100, Duration::from_secs(100), now).is_err()
        );
        let expected = now
            .checked_add(Duration::from_millis(250))
            .ok_or_else(|| anyhow::anyhow!("test deadline overflow"))?;
        assert_eq!(
            websocket_deadline(101, Duration::from_millis(100_750), now)?,
            expected
        );
        Ok(())
    }

    #[cfg(target_pointer_width = "64")]
    #[test]
    fn websocket_deadline_rejects_unrepresentable_expiration() {
        assert!(
            websocket_deadline(
                usize::MAX,
                Duration::ZERO,
                tokio::time::Instant::now()
            )
            .is_err()
        );
    }

    #[tokio::test]
    async fn websocket_admission_rechecks_shutdown_after_session_validation()
    -> anyhow::Result<()> {
        let expiry = usize::try_from(
            SystemTime::now()
                .duration_since(UNIX_EPOCH)?
                .as_secs()
                .saturating_add(60),
        )?;
        assert!(
            admit_websocket(None, expiry, async { Ok(()) })
                .await
                .is_ok()
        );
        assert_eq!(
            admit_websocket(None, expiry, async {
                Err(StatusCode::UNAUTHORIZED)
            })
            .await,
            Err(StatusCode::UNAUTHORIZED)
        );
        assert_eq!(
            admit_websocket(None, 0, async { Ok(()) }).await,
            Err(StatusCode::UNAUTHORIZED)
        );

        let (sender, receiver) = watch::channel(());
        let shutdown = WebSocketShutdown::from(receiver);
        assert_eq!(
            admit_websocket(Some(&shutdown), expiry, async move {
                drop(sender);
                tokio::task::yield_now().await;
                Ok(())
            })
            .await,
            Err(StatusCode::SERVICE_UNAVAILABLE)
        );
        let validated = std::cell::Cell::new(false);
        assert_eq!(
            admit_websocket(Some(&shutdown), expiry, async {
                validated.set(true);
                Ok(())
            })
            .await,
            Err(StatusCode::SERVICE_UNAVAILABLE)
        );
        assert!(!validated.get());
        Ok(())
    }

    #[tokio::test]
    async fn expired_websocket_stops_an_active_protocol() -> anyhow::Result<()>
    {
        let active = std::cell::Cell::new(false);
        let deadline = tokio::time::Instant::now()
            .checked_add(Duration::from_millis(100))
            .ok_or_else(|| anyhow::anyhow!("test deadline overflow"))?;
        let protocol = async {
            active.set(true);
            pending().await
        };
        let reason = tokio::time::timeout(
            Duration::from_secs(2),
            serve_websocket_until(protocol, deadline, None),
        )
        .await?;
        assert!(active.get());
        assert_eq!(reason, WebSocketEnd::Expired);
        Ok(())
    }

    #[tokio::test]
    async fn revoked_websocket_lifetime_never_polls_ready_protocol_work()
    -> anyhow::Result<()> {
        let polled = std::cell::Cell::new(false);
        let now = tokio::time::Instant::now();
        let deadline = now
            .checked_add(Duration::from_secs(30))
            .ok_or_else(|| anyhow::anyhow!("test deadline overflow"))?;
        let (sender, receiver) = watch::channel(());
        let shutdown = WebSocketShutdown::from(receiver);
        let tracked_copy = shutdown.clone();
        assert!(!tracked_copy.is_stopping());
        drop(sender);
        assert!(tracked_copy.is_stopping());

        assert_eq!(
            serve_websocket_until(async { polled.set(true) }, now, None).await,
            WebSocketEnd::Expired
        );
        assert_eq!(
            serve_websocket_until(
                async { polled.set(true) },
                deadline,
                Some(shutdown),
            )
            .await,
            WebSocketEnd::HostShutdown
        );
        assert!(!polled.get());
        assert_eq!(
            serve_websocket_until(async { polled.set(true) }, deadline, None)
                .await,
            WebSocketEnd::PeerClosed
        );
        assert!(polled.get());
        Ok(())
    }

    #[tokio::test]
    async fn host_shutdown_closes_an_open_websocket_and_refuses_new_upgrades()
    -> anyhow::Result<()> {
        use tokio::io::AsyncReadExt as _;
        use tokio::sync::Notify;

        let entered = Arc::new(Notify::new());
        let tracked_entry = Arc::clone(&entered);
        let (sender, receiver) = watch::channel(());
        let router = Router::new()
            .route(
                "/graphql",
                get(
                    move |Extension(shutdown): Extension<
                        WebSocketShutdown,
                    >,
                          ws: WebSocketUpgrade| {
                        let entered = Arc::clone(&tracked_entry);
                        async move {
                            if shutdown.is_stopping() {
                                return StatusCode::SERVICE_UNAVAILABLE
                                    .into_response();
                            }
                            let Some(deadline) = tokio::time::Instant::now()
                                .checked_add(Duration::from_secs(30))
                            else {
                                return StatusCode::SERVICE_UNAVAILABLE
                                    .into_response();
                            };
                            ws.on_upgrade(move |mut socket| async move {
                                let connection = async move {
                                    entered.notify_one();
                                    drop(socket.recv().await);
                                };
                                let _reason = serve_websocket_until(
                                    connection,
                                    deadline,
                                    Some(shutdown),
                                )
                                .await;
                            })
                        }
                    },
                ),
            )
            .layer(Extension(WebSocketShutdown::from(receiver)));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}/graphql", listener.local_addr()?);
        let server =
            tokio::spawn(async move { axum::serve(listener, router).await });
        let result = tokio::time::timeout(Duration::from_secs(5), async {
            let client = reqwest::Client::builder().no_proxy().build()?;
            let upgrade = || {
                client
                    .get(&endpoint)
                    .header("Connection", "Upgrade")
                    .header("Upgrade", "websocket")
                    .header("Sec-WebSocket-Version", "13")
                    .header("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ==")
            };
            let response = upgrade().send().await?;
            assert_eq!(response.status(), StatusCode::SWITCHING_PROTOCOLS);
            let mut socket = response.upgrade().await?;
            entered.notified().await;
            drop(sender);

            let mut buffer = [0];
            assert_eq!(socket.read(&mut buffer).await?, 0);
            assert_eq!(
                upgrade().send().await?.status(),
                StatusCode::SERVICE_UNAVAILABLE
            );
            Ok::<_, anyhow::Error>(())
        })
        .await;
        server.abort();
        match server.await {
            Ok(result) => result?,
            Err(error) if error.is_cancelled() => {},
            Err(error) => return Err(error.into()),
        }
        result?
    }

    struct AdmissionQuery;

    #[juniper::graphql_object]
    impl AdmissionQuery {
        fn ready() -> bool {
            true
        }
    }

    struct AdmissionSubscriptions;

    #[juniper::graphql_subscription]
    impl AdmissionSubscriptions {
        async fn waiting() -> futures::stream::BoxStream<'static, bool> {
            Box::pin(futures::stream::pending())
        }
    }

    #[tokio::test]
    async fn websocket_releases_capacity_when_an_operation_is_cancelled()
    -> anyhow::Result<()> {
        use futures::{SinkExt as _, StreamExt as _};
        use juniper_graphql_ws::graphql_transport_ws::{
            ClientMessage, Connection, Output, ServerMessage, SubscribePayload,
        };
        let schema = Arc::new(juniper::RootNode::new(
            AdmissionQuery,
            juniper::EmptyMutation::new(),
            AdmissionSubscriptions,
        ));
        let mut connection = Connection::new(
            schema,
            websocket_connection_config(())
                .with_keep_alive_interval(Duration::ZERO),
        );
        tokio::time::timeout(Duration::from_secs(3), async {
            connection
                .send(ClientMessage::ConnectionInit {
                    payload: Default::default(),
                })
                .await?;
            assert!(matches!(
                connection.next().await,
                Some(Output::Message(ServerMessage::ConnectionAck))
            ));

            let subscribe = |id: String, query: &str| ClientMessage::Subscribe {
                id,
                payload: SubscribePayload {
                    query: query.to_owned(),
                    variables: Default::default(),
                    operation_name: None,
                    extensions: Default::default(),
                },
            };
            for operation in 0..16 {
                connection
                    .send(subscribe(
                        operation.to_string(),
                        "subscription { waiting }",
                    ))
                    .await?;
            }
            connection
                .send(subscribe("overflow".to_owned(), "{ ready }"))
                .await?;
            assert!(matches!(
                connection.next().await,
                Some(Output::Message(ServerMessage::Error { id, .. })) if id == "overflow"
            ));
            assert!(matches!(
                connection.next().await,
                Some(Output::Message(ServerMessage::Complete { id })) if id == "overflow"
            ));
            connection
                .send(ClientMessage::Complete { id: "0".to_owned() })
                .await?;
            connection
                .send(subscribe("replacement".to_owned(), "{ ready }"))
                .await?;
            while let Some(message) = connection.next().await {
                match message {
                    Output::Message(ServerMessage::Next { id, .. })
                        if id == "replacement" => return Ok::<_, anyhow::Error>(()),
                    Output::Message(ServerMessage::Complete { id }) if id == "0" => {},
                    unexpected => anyhow::bail!("unexpected operation result: {unexpected:?}"),
                }
            }
            anyhow::bail!("replacement operation did not start")
        }).await?
    }

    #[tokio::test]
    async fn shared_runtime_exposes_the_gateway_span_context()
    -> anyhow::Result<()> {
        let telemetry = TelemetryConfig::Binary {
            name: "gateway-telemetry-test",
            version: "test",
        }
        .configure()?;
        let span = tracing::error_span!("gateway.test.operation");

        assert!(span.in_scope(current_trace_id).is_some());

        drop(span);
        drop(telemetry);
        Ok(())
    }

    #[test]
    fn header_extractor_preserves_w3c_remote_parent() {
        global::set_text_map_propagator(TraceContextPropagator::new());
        let mut headers = HeaderMap::new();
        let value = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
        let parsed = value.parse();
        assert!(parsed.is_ok());
        if let Ok(parsed) = parsed {
            headers.insert("traceparent", parsed);
        }

        let context = global::get_text_map_propagator(|propagator| {
            propagator.extract(&HeaderExtractor(&headers))
        });
        let span = context.span();

        assert!(span.span_context().is_remote());
        assert_eq!(
            span.span_context().trace_id().to_string(),
            "4bf92f3577b34da6a3ce929d0e0e4736"
        );
    }

    #[test]
    fn graphql_depth_limit_expands_fragments() {
        let request = GraphQLBatchRequest::Single(GraphQLRequest::new(
            "query { ontologies { ...Catalog } } fragment Catalog on Ontology { productionPublication { revisionId } }".to_owned(),
            None,
            None,
        ));

        let result = validate_request_depth(&request, 2);

        assert!(matches!(
            result,
            Err(message)
                if message
                    == "GraphQL selection depth exceeds the configured limit of 2"
        ));
    }
}
