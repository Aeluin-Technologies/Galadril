//! Mesh policies admit only the compiler workload to this private callback.

use std::sync::Arc;

use axum::Json;
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode};
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};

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
) -> Result<Json<Grant>, (StatusCode, &'static str)> {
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
        return Ok(Json(grant));
    }
    service
        .authorize_compiler(token, &request)
        .await
        .map(Json)
        .map_err(|_| (StatusCode::FORBIDDEN, "Delegation denied"))
}

#[cfg(test)]
mod tests {
    use axum::http::HeaderValue;

    use super::*;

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
