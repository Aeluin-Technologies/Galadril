//! Credential enrollment bypasses GraphQL variables and persistent operations.
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use axum::Json;
use axum::extract::{Extension, Request};
use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use serde_json::Value;
use tokio::time::{Duration, Instant};

use super::auth::Claims;
use super::plugin_vault::protected_body;
use super::server::{GatewayServices, request_context, validate_session};
use crate::application::usecases::control_plane::models::{
    AdminAction, CredentialCommand, ModelRequest, RuntimeInput,
};

const DEADLINE: &str = "x-galadril-effect-deadline";
const REQUEST_ID: &str = "x-galadril-effect-request-id";
const COMPLETE_ID: &str = "x-galadril-effect-complete-id";

fn window(headers: &HeaderMap) -> Result<(Instant, Option<HeaderValue>)> {
    let mut deadlines = headers.get_all(DEADLINE).iter();
    let mut ids = headers.get_all(REQUEST_ID).iter();
    let now = Instant::now();
    let (deadline, id) = match (deadlines.next(), ids.next()) {
        (None, None) => return Ok((now + Duration::from_secs(120), None)),
        (Some(deadline), Some(id)) => (deadline.to_str()?, id),
        _ => anyhow::bail!("Incomplete effect window"),
    };
    ensure!(
        deadlines.next().is_none() &&
            ids.next().is_none() &&
            deadline.len() == 13 &&
            deadline.bytes().all(|b| b.is_ascii_digit()) &&
            id.as_bytes().len() == 32 &&
            id.as_bytes()
                .iter()
                .all(|b| matches!(b,b'0'..=b'9'|b'a'..=b'f')),
        "Invalid effect headers"
    );
    let remaining = deadline
        .parse::<i64>()?
        .checked_sub(chrono::Utc::now().timestamp_millis())
        .context("Invalid deadline")?;
    ensure!(remaining > 0, "Expired effect");
    Ok((
        now + Duration::from_millis(u64::try_from(remaining.min(20_000))?),
        Some(id.clone()),
    ))
}

pub(super) const CREDENTIALS: &str = "/model-credentials/v1";
pub(super) const EXECUTE: &str = "/internal/models/execute";
pub(super) const RESOLVE: &str = "/internal/models/resolve";
pub(super) const MAX_BYTES: usize = 40 * 1024 * 1024;

fn json(value: Value) -> Response {
    ([(header::CACHE_CONTROL, "private, no-store")], Json(value))
        .into_response()
}

#[tracing::instrument(skip_all)]
pub(super) async fn owner(
    Extension(services): Extension<Arc<GatewayServices>>,
    claims: Claims,
    request: Request,
) -> Response {
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    if request
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split(';').next()) !=
        Some("application/json")
    {
        return StatusCode::UNSUPPORTED_MEDIA_TYPE.into_response();
    }
    let bytes = match protected_body(request.into_body()).await {
        Ok(value) => value,
        Err(status) => return status.into_response(),
    };
    let Ok(command) = serde_json::from_slice::<CredentialCommand>(&bytes)
    else {
        return StatusCode::BAD_REQUEST.into_response();
    };
    drop(bytes);
    let ctx = request_context(&services, claims.clone());
    let Ok(value) = services
        .control_plane
        .administer_models(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
            command.platform,
            AdminAction::Credential(command),
        )
        .await
    else {
        return StatusCode::FORBIDDEN.into_response();
    };
    if let Err(status) = validate_session(&services, &claims).await {
        return status.into_response();
    }
    json(value)
}

#[tracing::instrument(skip_all)]
pub(super) async fn inference(
    Extension(services): Extension<Arc<GatewayServices>>,
    request: Request,
) -> Response {
    let mut headers = request.headers().get_all(header::AUTHORIZATION).iter();
    let bearer = headers
        .next()
        .and_then(|header| header.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "));
    let Some(token) = bearer.filter(|_| headers.next().is_none()) else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    let Ok((runtime, workload)) = services
        .control_plane
        .models()
        .and_then(|service| service.authenticate(token))
    else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    let execute = request.uri().path() == EXECUTE;
    let Ok((deadline, ack)) = window(request.headers()) else {
        return StatusCode::BAD_REQUEST.into_response();
    };
    static ADMISSION: tokio::sync::Semaphore =
        tokio::sync::Semaphore::const_new(16);
    let Ok(_permit) = ADMISSION.try_acquire() else {
        return StatusCode::TOO_MANY_REQUESTS.into_response();
    };
    let run = async move {
        let Ok(body) = axum::body::to_bytes(
            request.into_body(),
            if execute { MAX_BYTES } else { 1024 },
        )
        .await
        else {
            return StatusCode::PAYLOAD_TOO_LARGE.into_response();
        };
        let result = if execute {
            let Ok(call) = serde_json::from_slice::<RuntimeInput>(&body)
            else {
                return StatusCode::BAD_REQUEST.into_response();
            };
            crate::adapters::model_deadline::within(
                deadline,
                runtime.execute(call, workload),
            )
            .await
        } else {
            let Ok(lookup) = serde_json::from_slice::<ModelRequest>(&body)
            else {
                return StatusCode::BAD_REQUEST.into_response();
            };
            runtime.resolve(lookup, workload).await
        };
        match result {
            Ok(value) => {
                let mut response = json(value);
                if execute && let Some(id) = ack {
                    response.headers_mut().insert(COMPLETE_ID, id);
                }
                response
            },
            Err(_) => (StatusCode::SERVICE_UNAVAILABLE, "Model unavailable")
                .into_response(),
        }
    };
    match tokio::time::timeout_at(deadline, run).await {
        Ok(response) => response,
        Err(_) => StatusCode::REQUEST_TIMEOUT.into_response(),
    }
}

#[cfg(test)]
#[path = "../../../../tests/support/model_deadline.rs"]
mod tests;
