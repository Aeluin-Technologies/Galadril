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
use crate::domain::upload::Route;

pub(super) const PATH: &str = "/internal/ingestion/permit";
const MOUNT: &str = "/run/ingestion-secrets/intake-key";
const DOMAIN: &[u8] = b"galadril.ingestion.permit.v1";
const CONTRACT: &str = "x-galadril-ingestion-contract";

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

fn projection_requested(headers: &HeaderMap) -> Option<bool> {
    let mut values = headers.get_all(CONTRACT).iter();
    match values.next() {
        None => Some(false),
        Some(value) if value == "2" && values.next().is_none() => Some(true),
        _ => None,
    }
}

/// Project the journal entry only after a live grant. The GOL fingerprint
/// binds the source and its deployment, including transferred block origins.
fn receipt(
    project: bool,
    tenant: &str,
    route: &Route,
    token: &str,
) -> serde_json::Value {
    let permit = json!({
        "pipeline_id": route.pipeline_id,
        "revision_id": route.revision_id,
        "source_id": route.source_id,
        "gol_admission": token
    });
    if !project {
        return permit;
    }
    json!({
        "permit": permit,
        "binding": {
            "tenant": tenant,
            "ontology_id": route.ontology_id,
            "symbol_key": route.symbol_key,
            "generation": route.generation,
            "source_revision": route.source_revision,
            "block_id": route.block_id,
            "fingerprint": route.fingerprint
        }
    })
}

pub(super) async fn issue(
    Extension(services): Extension<Arc<GatewayServices>>,
    headers: HeaderMap,
    Json(evidence): Json<Evidence>,
) -> Response {
    if authorized(&headers, services.ingestion_key.as_ref()).is_none() {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    let Some(project) = projection_requested(&headers) else {
        return StatusCode::BAD_REQUEST.into_response();
    };
    match services.uploads.permit(&evidence).await {
        Ok(Decision::Refused) => StatusCode::NO_CONTENT.into_response(),
        Ok(Decision::Retry) => StatusCode::CONFLICT.into_response(),
        Err(_) => StatusCode::SERVICE_UNAVAILABLE.into_response(),
        Ok(Decision::Granted {
            tenant,
            route,
            token,
        }) => (
            [(header::CACHE_CONTROL, "private, no-store")],
            Json(receipt(project, &tenant, &route, &token)),
        )
            .into_response(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_single_explicit_version_selects_the_projection() -> Result<()> {
        let mut headers = HeaderMap::new();
        assert_eq!(projection_requested(&headers), Some(false));
        headers.insert(CONTRACT, "2".parse()?);
        assert_eq!(projection_requested(&headers), Some(true));
        headers.append(CONTRACT, "2".parse()?);
        assert_eq!(projection_requested(&headers), None);
        headers.insert(CONTRACT, "2, 2".parse()?);
        assert_eq!(projection_requested(&headers), None);
        headers.insert(CONTRACT, "3".parse()?);
        assert_eq!(projection_requested(&headers), None);
        Ok(())
    }

    #[test]
    fn only_the_opted_in_client_gets_the_journal_projection() {
        let route = Route {
            ontology_id: "lab.samples".into(),
            symbol_key: "lab.samples::Sample".into(),
            generation: "a".repeat(32),
            source_revision: "b".repeat(64),
            capability_id: None,
            capability_version: None,
            pipeline_id: "root".into(),
            revision_id: "c".repeat(64),
            source_id: "source".into(),
            block_id: "observe".into(),
            fingerprint: "d".repeat(64),
            attach_only: false,
        };
        let legacy = json!({
            "pipeline_id": "root",
            "revision_id": "c".repeat(64),
            "source_id": "source",
            "gol_admission": "locator"
        });
        assert_eq!(receipt(false, "lab", &route, "locator"), legacy);
        assert_eq!(
            receipt(true, "lab", &route, "locator"),
            json!({
                "permit": legacy,
                "binding": {
                    "tenant": "lab",
                    "ontology_id": "lab.samples",
                    "symbol_key": "lab.samples::Sample",
                    "generation": "a".repeat(32),
                    "source_revision": "b".repeat(64),
                    "block_id": "observe",
                    "fingerprint": "d".repeat(64)
                }
            })
        );
    }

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
