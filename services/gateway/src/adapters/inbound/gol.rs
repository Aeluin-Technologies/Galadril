//! The private worker channel carries opaque admissions, never caller
//! clearance.

mod wire;

use std::sync::Arc;

use axum::Json;
use axum::body::Body;
use axum::extract::Extension;
use axum::http::{Request, StatusCode, header};
use axum::response::{IntoResponse, Response};
use galadril_telemetry::contract::{ErrorCode, emit_gol_worker_failed};
use uuid::Uuid;
pub(crate) use wire::enforce_content_length;
pub(crate) const ATTACHMENT_RECEIVER_PATH: &str =
    wire::ATTACHMENT_RECEIVER_PATH;

use crate::adapters::inbound::graphql::server::GatewayServices;
use crate::application::usecases::gol::{
    DocumentReceiveOutcome, DocumentReceiverRequest,
};
pub(crate) const DOCUMENT_RECEIVER_PATH: &str = wire::DOCUMENT_RECEIVER_PATH;
use crate::application::usecases::gol::runtime::{
    AttachmentReceiverRequest, EffectAuthority, EffectRequest, RuntimeError,
    RuntimeOpenRequest,
};

/// Authenticates normal opens and explicit re-admission from signed lineage.
#[tracing::instrument(name = "gol.http.runtime", skip_all)]
pub async fn open(
    Extension(services): Extension<Arc<GatewayServices>>,
    request: Request<Body>,
) -> Response {
    let request =
        match wire::decode::<RuntimeOpenRequest>(request, 72 * 1024, |key| {
            services.gol.verify_worker_key(key)
        })
        .await
        {
            Ok(request) => request,
            Err(failure) => return failure.into_response(),
        };
    match request {
        RuntimeOpenRequest::Partition(request) => {
            match services.gol.runtime_partition(request).await {
                Ok(value) => {
                    ([(header::CACHE_CONTROL, "no-store")], Json(value))
                        .into_response()
                },
                Err(error) => failure(error),
            }
        },
        RuntimeOpenRequest::Open(request) => {
            match services.gol.runtime_open(request).await {
                Ok(lease) => {
                    ([(header::CACHE_CONTROL, "no-store")], Json(lease))
                        .into_response()
                },
                Err(error) => failure(error),
            }
        },
        RuntimeOpenRequest::Resume(request) => {
            match services.gol.runtime_resume(request).await {
                Ok(admission) => {
                    ([(header::CACHE_CONTROL, "no-store")], Json(admission))
                        .into_response()
                },
                Err(error) => failure(error),
            }
        },
        RuntimeOpenRequest::Checkpoint(request) => {
            match services.gol.runtime_checkpoint(request).await {
                Ok(checkpoint) => {
                    ([(header::CACHE_CONTROL, "no-store")], Json(checkpoint))
                        .into_response()
                },
                Err(error) => failure(error),
            }
        },
    }
}

/// The host validates the exact value and retained dependencies before
/// release.
#[tracing::instrument(
    name = "gol.http.effect",
    skip_all,
    fields(gol.failure.phase = tracing::field::Empty, otel.status_code = tracing::field::Empty)
)]
pub async fn effect(
    Extension(services): Extension<Arc<GatewayServices>>,
    request: Request<Body>,
) -> Response {
    let authority =
        if wire::authenticates_handoff_issuer(request.headers(), |key| {
            services.gol.verify_handoff_issuer_key(key)
        }) {
            EffectAuthority::BrokerIssuer
        } else {
            EffectAuthority::Worker
        };
    let request =
        match wire::decode::<EffectRequest>(request, 160 * 1024, |key| {
            services.gol.verify_worker_key(key)
        })
        .await
        {
            Ok(request) => request,
            Err(failure) => {
                let span = tracing::Span::current();
                span.record("otel.status_code", "ERROR");
                span.record("gol.failure.phase", "worker_request");
                return failure.into_response();
            },
        };
    match services.gol.runtime_effect(request, authority).await {
        Ok(decision) => {
            ([(header::CACHE_CONTROL, "no-store")], Json(decision))
                .into_response()
        },
        Err(error) => {
            tracing::Span::current().record("otel.status_code", "ERROR");
            failure(error)
        },
    }
}

/// Scribe claims and settles one signed, still-held attachment transfer.
#[tracing::instrument(name = "gol.http.attachment_receiver", skip_all)]
pub async fn attachment_receiver(
    Extension(services): Extension<Arc<GatewayServices>>,
    request: Request<Body>,
) -> Response {
    let request = match wire::decode_attachment_receiver::<
        AttachmentReceiverRequest,
    >(request, |key| {
        services.gol.verify_attachment_receiver_key(key)
    })
    .await
    {
        Ok(request) => request,
        Err(error) => return error.into_response(),
    };
    match services.gol.attachment_receiver(request) {
        Ok(()) => (
            [(header::CACHE_CONTROL, "no-store")],
            Json(serde_json::json!({"allowed": true})),
        )
            .into_response(),
        Err(error) => failure(error),
    }
}

/// Receives an opaque document grant from the independently authenticated
/// Scribe host.
#[tracing::instrument(name = "gol.http.document_receiver", skip_all)]
pub async fn document_receiver(
    Extension(services): Extension<Arc<GatewayServices>>,
    request: Request<Body>,
) -> Response {
    let request =
        match wire::decode_document_receiver::<DocumentReceiverRequest>(
            request,
            |key| services.gol.verify_document_receiver_key(key),
        )
        .await
        {
            Ok(request) => request,
            Err(error) => return error.into_response(),
        };
    match services.gol.document_receiver(request) {
        Ok(DocumentReceiveOutcome::Body(delivery)) => (
            [
                (header::CACHE_CONTROL, "no-store"),
                (header::CONTENT_TYPE, "application/octet-stream"),
            ],
            Body::from_stream(delivery.frames()),
        )
            .into_response(),
        Ok(DocumentReceiveOutcome::Finished) => (
            [(header::CACHE_CONTROL, "no-store")],
            Json(serde_json::json!({"allowed": true})),
        )
            .into_response(),
        Err(error) => failure(error),
    }
}

fn failure(error: RuntimeError) -> Response {
    let code = match error {
        RuntimeError::Invalid => ErrorCode::InvalidInput,
        RuntimeError::Denied => ErrorCode::AccessDenied,
        RuntimeError::Unavailable => ErrorCode::Unavailable,
    };
    let status = StatusCode::from_u16(code.http_status())
        .unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    let mut buffer = Uuid::encode_buffer();
    let occurrence: &str =
        Uuid::new_v4().hyphenated().encode_lower(&mut buffer);
    emit_gol_worker_failed(code, occurrence);
    (
        status,
        [
            (header::CACHE_CONTROL.as_str(), "no-store"),
            ("x-galadril-error-code", code.as_str()),
            ("x-galadril-error-occurrence-id", occurrence),
        ],
        "GOL operation unavailable",
    )
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worker_failures_carry_safe_correlation_fields() -> anyhow::Result<()> {
        let response = failure(RuntimeError::Denied);
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        assert_eq!(
            response.headers().get("x-galadril-error-code"),
            Some(&axum::http::HeaderValue::from_static("access_denied"))
        );
        let value = response
            .headers()
            .get("x-galadril-error-occurrence-id")
            .ok_or_else(|| {
            anyhow::anyhow!("missing failure occurrence")
        })?;
        assert_eq!(
            uuid::Uuid::parse_str(value.to_str()?)?.get_version(),
            Some(uuid::Version::Random)
        );
        Ok(())
    }
}
