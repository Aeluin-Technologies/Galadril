//! Authenticate the worker channel before allocating or interpreting its body.

use axum::body::{Body, to_bytes};
use axum::extract::DefaultBodyLimit;
use axum::http::{HeaderMap, Method, Request, StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use serde::de::DeserializeOwned;

const WORKER_HEADER: &str = "x-galadril-gol-worker-key";
const HANDOFF_ISSUER_HEADER: &str = "x-galadril-gol-handoff-key";
const ATTACHMENT_RECEIVER_HEADER: &str = "x-galadril-scribe-attachment-key";
pub(super) const ATTACHMENT_RECEIVER_PATH: &str =
    "/internal/gol/attachment-receiver";

const DOCUMENT_RECEIVER_HEADER: &str =
    "x-galadril-scribe-document-receiver-key";
pub(super) const DOCUMENT_RECEIVER_PATH: &str =
    "/internal/gol/document-receiver";

/// A metadata-safe rejection from the private request decoder.
pub(crate) enum DecodeFailure {
    Forbidden,
    InvalidBody,
}

impl IntoResponse for DecodeFailure {
    fn into_response(self) -> Response {
        let status = match self {
            Self::Forbidden => StatusCode::FORBIDDEN,
            Self::InvalidBody => StatusCode::BAD_REQUEST,
        };
        failure(status)
    }
}

/// A job handle alone never establishes the trusted dispatcher identity.
pub(crate) async fn decode<T: DeserializeOwned>(
    request: Request<Body>,
    limit: usize,
    verify: impl FnOnce(&str) -> bool,
) -> Result<T, DecodeFailure> {
    decode_with_header(request, limit, WORKER_HEADER, verify).await
}

/// The receiver uses its own mandatory header before any request data is read.
pub(crate) async fn decode_attachment_receiver<T: DeserializeOwned>(
    request: Request<Body>,
    verify: impl FnOnce(&str) -> bool,
) -> Result<T, DecodeFailure> {
    decode_with_header(request, 8 * 1024, ATTACHMENT_RECEIVER_HEADER, verify)
        .await
}

/// Requires the dedicated receiver key before reading document claim data.
pub(crate) async fn decode_document_receiver<T: DeserializeOwned>(
    request: Request<Body>,
    verify: impl FnOnce(&str) -> bool,
) -> Result<T, DecodeFailure> {
    decode_with_header(request, 8 * 1024, DOCUMENT_RECEIVER_HEADER, verify)
        .await
}

async fn decode_with_header<T: DeserializeOwned>(
    request: Request<Body>,
    limit: usize,
    header: &'static str,
    verify: impl FnOnce(&str) -> bool,
) -> Result<T, DecodeFailure> {
    if !authenticates_key(request.headers(), header, verify) {
        return Err(DecodeFailure::Forbidden);
    }
    if !declares_json(request.headers()) {
        return Err(DecodeFailure::InvalidBody);
    }

    let bytes = to_bytes(request.into_body(), limit)
        .await
        .map_err(|_| DecodeFailure::InvalidBody)?;
    serde_json::from_slice(&bytes).map_err(|_| DecodeFailure::InvalidBody)
}

/// Independent authentication for the broker input signer.
pub(crate) fn authenticates_handoff_issuer(
    headers: &HeaderMap,
    verify: impl FnOnce(&str) -> bool,
) -> bool {
    authenticates_key(headers, HANDOFF_ISSUER_HEADER, verify)
}

fn authenticates_key(
    headers: &HeaderMap,
    header: &'static str,
    verify: impl FnOnce(&str) -> bool,
) -> bool {
    let mut keys = headers.get_all(header).iter();
    let key =
        keys.next()
            .and_then(|value| value.to_str().ok())
            .filter(|value| {
                value.len() == 64 &&
                    value.bytes().all(|byte| byte.is_ascii_hexdigit())
            });
    keys.next().is_none() && key.is_some_and(verify)
}

fn declares_json(headers: &HeaderMap) -> bool {
    let mut content_types = headers.get_all(header::CONTENT_TYPE).iter();
    let media_type = content_types
        .next()
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.split(';').next());
    content_types.next().is_none() &&
        media_type.is_some_and(|value| {
            value.trim().eq_ignore_ascii_case("application/json")
        })
}

/// Denial responses never reveal policy, target or parser implementation
/// details.
pub(crate) fn failure(status: StatusCode) -> Response {
    (
        status,
        [(header::CACHE_CONTROL, "no-store")],
        "GOL operation unavailable",
    )
        .into_response()
}

/// Preserves public request limits while private decoders own worker
/// authentication.
pub(crate) async fn enforce_content_length(
    mut request: Request<Body>,
    next: Next,
    maximum: usize,
) -> Response {
    if request.method() == Method::POST &&
        matches!(
            request.uri().path(),
            "/internal/gol/runtime" |
                "/internal/gol/effect" |
                ATTACHMENT_RECEIVER_PATH |
                DOCUMENT_RECEIVER_PATH
        )
    {
        return next.run(request).await;
    }
    let oversized = request
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.parse::<usize>().ok())
        .is_some_and(|length| length > maximum);
    if oversized {
        return (
            StatusCode::PAYLOAD_TOO_LARGE,
            "GraphQL request body exceeds the configured limit",
        )
            .into_response();
    }
    DefaultBodyLimit::max(maximum).apply(&mut request);
    next.run(request).await
}
