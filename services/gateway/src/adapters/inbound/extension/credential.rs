//! Signed, one-use connector handoff. No bearer selects this sink.

use std::sync::Arc;

use axum::body::{Body, to_bytes};
use axum::extract::Extension;
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};

use super::GatewayServices;
use crate::application::usecases::vault::Connector;

fn proof(headers: &HeaderMap) -> Option<[u8; 32]> {
    let mut values = headers.get_all("x-credential-proof").iter();
    let value = values.next()?.to_str().ok()?;
    if values.next().is_some() ||
        value.len() != 64 ||
        !value.bytes().all(|byte| {
            byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
        })
    {
        return None;
    }
    let mut bytes = [0; 32];
    for (byte, pair) in
        bytes.iter_mut().zip(value.as_bytes().as_chunks::<2>().0)
    {
        *byte =
            u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok()?;
    }
    Some(bytes)
}

#[tracing::instrument(skip_all)]
pub(crate) async fn authenticate(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    body: Body,
) -> Response {
    let Ok(bytes) = to_bytes(body, 4096).await else {
        return StatusCode::PAYLOAD_TOO_LARGE.into_response();
    };
    let Some(signature) = proof(&headers) else {
        return StatusCode::FORBIDDEN.into_response();
    };
    let connector = Connector {
        extension: &services.extension,
        pipelines: &services.pipelines,
        instances: &services.instances,
        vault: &services.vault,
    };
    match connector.handoff(&signature, &bytes).await {
        Ok(envelope) => {
            ([(header::CACHE_CONTROL, "private, no-store")], envelope)
                .into_response()
        },
        Err(_) => {
            tracing::warn!(event.name = "plugin_vault.authentication.denied");
            StatusCode::FORBIDDEN.into_response()
        },
    }
}

#[cfg(test)]
mod tests {
    use axum::http::HeaderValue;

    use super::*;

    #[test]
    fn only_a_single_canonical_workload_proof_is_accepted()
    -> anyhow::Result<()> {
        let mut headers = HeaderMap::new();
        let name = "x-credential-proof";
        assert!(proof(&headers).is_none());
        for malformed in [
            "ff".repeat(31),
            "ff".repeat(33),
            "+1".repeat(32),
            "BB".repeat(32),
        ] {
            headers.insert(name, HeaderValue::from_str(&malformed)?);
            assert!(proof(&headers).is_none());
        }
        let valid = HeaderValue::from_str(&"ab".repeat(32))?;
        headers.insert(name, valid.clone());
        assert_eq!(proof(&headers), Some([0xab; 32]));
        headers.append(name, valid);
        assert!(proof(&headers).is_none());
        Ok(())
    }
}
