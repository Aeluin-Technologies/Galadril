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

fn execution_input(headers: &HeaderMap) -> anyhow::Result<Option<[u8; 32]>> {
    let mut values = headers.get_all("x-galadril-execution-input").iter();
    let Some(value) = values.next() else {
        return Ok(None);
    };
    anyhow::ensure!(
        values.next().is_none() && value.len() <= 160,
        "Invalid input digest"
    );
    Ok(Some(serde_json::from_slice(value.as_bytes())?))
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
    let denied = (StatusCode::FORBIDDEN, "Delegation denied");
    let input = execution_input(&headers).map_err(|_| denied)?;
    if input.is_some() &&
        (request.action != Action::Use || request.template.is_none())
    {
        return Err(denied);
    }
    if (request.action == Action::Bind || input.is_some()) &&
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
    let grant = match tools
        .authorize_workspace_compiler(token, &request)
        .await
        .map_err(|_| denied)?
    {
        Some(grant) => grant,
        None => service
            .authorize_compiler(token, &request)
            .await
            .map_err(|_| denied)?,
    };
    let Some(input) = input else {
        return Ok(grant_response(grant));
    };
    if !grant.bindings.is_empty() {
        return Err(denied);
    }
    let record = serde_json::to_vec(&("compile.v1", &grant, &request))
        .map_err(|_| denied)?;
    let delegation = crate::adapters::execution::delegate(
        crate::adapters::execution::Work::Compile,
        &grant.tenant,
        record,
        input,
    )
    .await
    .map_err(|_| denied)?;
    let bytes = serde_json::to_vec(&delegation).map_err(|_| denied)?;
    let mut header_value =
        axum::http::HeaderValue::from_bytes(&bytes).map_err(|_| denied)?;
    header_value.set_sensitive(true);
    let mut response = grant_response(grant);
    response
        .headers_mut()
        .insert("x-galadril-execution-grant", header_value);
    response.headers_mut().insert(
        header::CACHE_CONTROL,
        axum::http::HeaderValue::from_static("private, no-store"),
    );
    Ok(response)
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
    fn execution_digest_requires_a_single_exact_value() -> anyhow::Result<()> {
        let mut headers = HeaderMap::new();
        assert_eq!(execution_input(&headers)?, None);
        let name = "x-galadril-execution-input";
        headers.insert(name, HeaderValue::from_static("[]"));
        assert!(execution_input(&headers).is_err());
        let hash =
            HeaderValue::from_str(&serde_json::to_string(&[1_u8; 32])?)?;
        headers.insert(name, hash.clone());
        assert_eq!(execution_input(&headers)?, Some([1_u8; 32]));
        headers.append(name, hash);
        assert!(execution_input(&headers).is_err());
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
