//! Mesh policies admit only the compiler workload to this private callback.

use std::sync::Arc;

use axum::Json;
use axum::body::Bytes;
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};
use secrecy::zeroize::{Zeroize as _, Zeroizing};

use crate::application::usecases::chat_tools::ChatTools;
use crate::application::usecases::pengolo::{
    PengoloService, compiler_binding_key_matches,
};

/// Extracts the binding credential only when the header has one value.
fn binding_key(headers: &HeaderMap) -> Option<&str> {
    let mut values = headers.get_all("x-galadril-compiler-binding").iter();
    let key = values.next()?.to_str().ok()?;
    values.next().is_none().then_some(key)
}

/// The compiler caps binding responses at 16 KiB. Serialize into a fixed
/// allocation so a reallocation cannot discard a plaintext prefix.
fn grant_response(mut grant: Grant) -> Response {
    if grant.bindings.is_empty() {
        return Json(grant).into_response();
    }
    const LIMIT: usize = 16_384;
    let mut buffer = Zeroizing::new(vec![0_u8; LIMIT]);
    let mut tail = buffer.as_mut_slice();
    let result = serde_json::to_writer(&mut tail, &grant);
    for value in grant.bindings.values_mut() {
        if let serde_json::Value::String(text) = value {
            text.zeroize();
        }
    }
    if result.is_err() {
        return StatusCode::FORBIDDEN.into_response();
    }
    let used = LIMIT - tail.len();
    buffer.truncate(used);
    (
        [
            (header::CACHE_CONTROL, "private, no-store"),
            (header::CONTENT_TYPE, "application/json"),
        ],
        Bytes::from_owner(buffer),
    )
        .into_response()
}

/// Rechecks a compiler callback against the current delegated authority.
/// Binding additionally requires the compiler workload's dedicated key.
///
/// # Errors
///
/// Returns an error if a bind request lacks one valid binding credential,
/// the bearer is missing or ambiguous, the compiler is unavailable, or live
/// delegation fails.
pub async fn authorize(
    Extension(service): Extension<Arc<PengoloService>>,
    Extension(tools): Extension<Arc<ChatTools>>,
    headers: HeaderMap,
    Json(request): Json<AuthorizationRequest>,
) -> Result<Response, (StatusCode, &'static str)> {
    if request.action == Action::Bind &&
        !binding_key(&headers).is_some_and(compiler_binding_key_matches)
    {
        return Err((StatusCode::FORBIDDEN, "Binding authorization denied"));
    }
    let mut headers = headers.get_all("authorization").iter();
    let token = headers
        .next()
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or((StatusCode::UNAUTHORIZED, "Delegation required"))?;
    if headers.next().is_some() || !tools.document_compiler_enabled() {
        return Err((StatusCode::FORBIDDEN, "Compiler unavailable"));
    }
    if let Some(grant) = tools
        .authorize_workspace_compiler(token, &request)
        .await
        .map_err(|_| (StatusCode::FORBIDDEN, "Delegation denied"))?
    {
        return Ok(grant_response(grant));
    }
    service
        .authorize_compiler(token, &request)
        .await
        .map(grant_response)
        .map_err(|_| (StatusCode::FORBIDDEN, "Delegation denied"))
}

#[cfg(test)]
mod tests {
    use axum::http::HeaderValue;

    use super::*;

    #[tokio::test]
    async fn private_grants_are_never_cached_or_partially_serialized()
    -> anyhow::Result<()> {
        let grant = |value: &str| Grant {
            tenant: "tenant".into(),
            actor: "owner".into(),
            generation: "run".into(),
            project: None,
            temporary_session: None,
            bindings: std::collections::BTreeMap::from([(
                "vault_name".into(),
                serde_json::json!(value),
            )]),
        };
        let response = grant_response(grant("fixture"));
        assert_eq!(
            response
                .headers()
                .get(header::CACHE_CONTROL)
                .and_then(|v| v.to_str().ok()),
            Some("private, no-store")
        );
        let body = axum::body::to_bytes(response.into_body(), 16_384).await?;
        assert!(serde_json::from_slice::<Grant>(&body)? == grant("fixture"));
        let oversized = grant_response(grant(&"x".repeat(16_384)));
        assert_eq!(oversized.status(), StatusCode::FORBIDDEN);
        assert!(
            axum::body::to_bytes(oversized.into_body(), 1)
                .await?
                .is_empty()
        );
        Ok(())
    }

    #[test]
    fn compiler_binding_header_requires_a_single_value() {
        let name = "x-galadril-compiler-binding";
        let mut headers = HeaderMap::new();
        assert_eq!(binding_key(&headers), None);

        headers.append(name, HeaderValue::from_static("fixture"));
        assert_eq!(binding_key(&headers), Some("fixture"));

        headers.append(name, HeaderValue::from_static("fixture"));
        assert_eq!(binding_key(&headers), None);
    }
}
