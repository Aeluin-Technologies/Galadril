//! Dedicated fail-closed authorization channel for the authenticated Intake
//! workload.
use std::io::Read as _;
use std::sync::Arc;

use anyhow::{Result, ensure};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::{Extension, Json};
use ring::hmac;
use secrecy::zeroize::Zeroizing;
use serde_json::json;

use super::server::GatewayServices;
use crate::application::usecases::uploads::{Decision, Evidence};

pub(super) const PATH: &str = "/internal/ingestion/permit";
const MOUNT: &str = "/run/ingestion-secrets/intake-key";
const DOMAIN: &[u8] = b"galadril.ingestion.permit.v1";

/// # Errors
/// A configured mount must contain exactly one 32-byte deployment key.
pub(crate) fn key() -> Result<Option<hmac::Key>> {
    let Some(path) = std::env::var_os("GALADRIL_INGESTION_KEY_FILE") else {
        return Ok(None);
    };
    ensure!(path == MOUNT, "Invalid ingestion workload mount");
    let mut file = std::fs::File::open(MOUNT)?;
    let metadata = file.metadata()?;
    ensure!(
        metadata.is_file() && metadata.len() == 32,
        "Invalid ingestion workload key"
    );
    let mut bytes = Zeroizing::new([0u8; 32]);
    file.read_exact(&mut *bytes)?;
    Ok(Some(hmac::Key::new(hmac::HMAC_SHA256, &*bytes)))
}

fn authorized(headers: &HeaderMap, key: Option<&hmac::Key>) -> Option<()> {
    let mut values = headers.get_all(header::AUTHORIZATION).iter();
    let encoded = values.next()?.to_str().ok()?.strip_prefix("Bearer ")?;
    if values.next().is_some() ||
        encoded.len() != 64 ||
        !encoded.bytes().all(|c| c.is_ascii_hexdigit())
    {
        return None;
    }
    let mut raw = Zeroizing::new([0u8; 32]);
    for (out, bytes) in
        raw.iter_mut().zip(encoded.as_bytes().as_chunks::<2>().0)
    {
        *out =
            u8::from_str_radix(std::str::from_utf8(bytes).ok()?, 16).ok()?;
    }
    let proof = hmac::sign(&hmac::Key::new(hmac::HMAC_SHA256, &*raw), DOMAIN);
    hmac::verify(key?, DOMAIN, proof.as_ref()).ok()
}

pub(super) async fn issue(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(evidence): Json<Evidence>,
) -> Response {
    if authorized(&headers, services.ingestion_key.as_ref()).is_none() {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    match services.uploads.permit(&evidence).await {
        Ok(Decision::Refused) => StatusCode::NO_CONTENT.into_response(),
        Ok(Decision::Retry) => StatusCode::CONFLICT.into_response(),
        Err(_) => StatusCode::SERVICE_UNAVAILABLE.into_response(),
        Ok(Decision::Granted { route, token }) => {
            let receipt = json!({
                "pipeline_id": route.pipeline_id,
                "revision_id": route.revision_id,
                "source_id": route.source_id,
                "gol_admission": token
            });
            (
                [(header::CACHE_CONTROL, "private, no-store")],
                Json(receipt),
            )
                .into_response()
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_single_exact_workload_credential_can_authorize_intake()
    -> Result<()> {
        let bytes = uuid::Uuid::new_v4().simple().to_string();
        let key = hmac::Key::new(hmac::HMAC_SHA256, bytes.as_bytes());
        let mut headers = HeaderMap::new();
        let text = format!(
            "Bearer {}",
            bytes
                .as_bytes()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<Vec<_>>()
                .join("")
        );
        headers.insert(header::AUTHORIZATION, text.parse()?);
        assert!(authorized(&headers, None).is_none());
        assert!(authorized(&headers, Some(&key)).is_some());
        headers.append(header::AUTHORIZATION, text.parse()?);
        assert!(authorized(&headers, Some(&key)).is_none());
        headers.insert(
            header::AUTHORIZATION,
            format!("Bearer {}", "+1".repeat(32)).parse()?,
        );
        let noncanonical = hmac::Key::new(hmac::HMAC_SHA256, &[1; 32]);
        assert!(authorized(&headers, Some(&noncanonical)).is_none());
        Ok(())
    }
}
