//! Inbound adapter.

pub mod chat_tools;
pub mod document_compiler;
#[forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]
pub mod gol;
// Juniper's generated GraphQL methods set their own documentation lint levels.
pub mod extension;
pub mod graphql;
pub(crate) mod lifecycle;
#[forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]
pub mod mcp_tools;
pub mod pengolo;
mod resource_policy;
pub mod sso;

/// Returns one unambiguous callback credential borrowed from the request.
fn callback_bearer(headers: &axum::http::HeaderMap) -> Option<&str> {
    let mut values = headers.get_all(axum::http::header::AUTHORIZATION).iter();
    let value = values.next()?;
    if values.next().is_some() {
        return None;
    }

    value
        .to_str()
        .ok()?
        .strip_prefix("Bearer ")
        .filter(|token| !token.is_empty())
}

#[cfg(test)]
mod tests {
    #[test]
    fn callback_bearer_requires_one_nonempty_credential() {
        use axum::http::header::AUTHORIZATION;
        use axum::http::{HeaderMap, HeaderValue};

        let mut headers = HeaderMap::new();
        assert_eq!(super::callback_bearer(&headers), None);
        headers.insert(AUTHORIZATION, HeaderValue::from_static("Bearer "));
        assert_eq!(super::callback_bearer(&headers), None);
        headers
            .insert(AUTHORIZATION, HeaderValue::from_static("Bearer fixture"));
        assert_eq!(super::callback_bearer(&headers), Some("fixture"));
        headers
            .append(AUTHORIZATION, HeaderValue::from_static("Bearer fixture"));
        assert_eq!(super::callback_bearer(&headers), None);
    }
}
