//! Loopback-only test peers for the isolated OCI observability scenario.
//! These script decisions, not live Gateway policy or Registry persistence.

mod journal;
mod objects;
mod registry;
#[cfg(test)]
mod tests;

use std::collections::HashMap;
use std::fmt::Write as _;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use anyhow::{Result, ensure};
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use axum::{Json, Router};
use serde_json::{Value, json};
use subtle::ConstantTimeEq;
use tokio::net::TcpListener;
use tonic::transport::Server;
use tonic::transport::server::TcpIncoming;

use crate::journal::{Decision, Entry, Phase};

struct Fixture {
    bearer: String,
    entries: Mutex<HashMap<String, Entry>>,
}

fn identity() -> Result<String> {
    let bytes = std::fs::read("/fixture/intake-key")?;
    ensure!(bytes.len() == 32);
    let mut bearer = String::from("Bearer ");
    for byte in bytes {
        write!(bearer, "{byte:02x}")?;
    }
    Ok(bearer)
}

impl Fixture {
    fn authorize(
        &self,
        headers: &HeaderMap,
        request: Value,
    ) -> Option<(u8, Phase, Decision)> {
        let token = headers.get("authorization")?.as_bytes();
        if headers.get("x-galadril-ingestion-contract")? != "2" ||
            !bool::from(token.ct_eq(self.bearer.as_bytes()))
        {
            return None;
        }
        let key = request.get("object_key")?.as_str()?;
        self.entries.lock().ok()?.get_mut(key)?.check(request).ok()
    }
}

fn grant(slot: u8) -> Json<Value> {
    Json(json!({
        "permit":{
            "pipeline_id":"daily", "revision_id":registry::REVISION,
            "source_id":"samples", "gol_admission":format!("renewed-{slot}")
        },
        "binding":{
            "tenant":"lab", "ontology_id":"lab.samples",
            "symbol_key":"lab.samples::Sample",
            "generation":"902bc87324ef4c28912f48eb5480cd0d",
            "source_revision":"a".repeat(64), "block_id":"process",
            "fingerprint":"b".repeat(64)
        }
    }))
}

async fn permit(
    State(fixture): State<Arc<Fixture>>,
    headers: HeaderMap,
    Json(request): Json<Value>,
) -> Response {
    let Some((slot, phase, decision)) = fixture.authorize(&headers, request)
    else {
        return StatusCode::FORBIDDEN.into_response();
    };
    let event = match (&decision, phase) {
        (Decision::Fail, _) => "failed",
        (Decision::Deny, _) => "denied",
        (_, Phase::Read) => "read",
        (_, Phase::Publish) => "publish",
        (_, Phase::Published) => "published",
        (_, Phase::Rejected) => "rejected",
    };
    let Ok(elapsed) = SystemTime::now().duration_since(UNIX_EPOCH) else {
        return StatusCode::INTERNAL_SERVER_ERROR.into_response();
    };
    let ms = elapsed.as_millis();
    println!("{}", json!({"slot":slot, "phase":event, "ms":ms}));
    match (slot, phase) {
        (2, Phase::Read) => {
            tokio::time::sleep(Duration::from_millis(1500)).await;
        },
        (45, Phase::Read) => {
            tokio::time::sleep(Duration::from_secs(7)).await;
        },
        _ => {},
    }
    match decision {
        Decision::Grant => grant(slot).into_response(),
        Decision::Deny => StatusCode::NO_CONTENT.into_response(),
        Decision::Fail => StatusCode::SERVICE_UNAVAILABLE.into_response(),
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let fixture = Arc::new(Fixture {
        bearer: identity()?,
        entries: Mutex::new(objects::fixtures().await?),
    });
    let api = Router::new()
        .route("/internal/ingestion/permit", post(permit))
        .layer(DefaultBodyLimit::max(8192))
        .with_state(fixture);
    let http = TcpListener::bind("127.0.0.1:8081").await?;
    let grpc = TcpIncoming::bind("127.0.0.1:50054".parse()?)?;
    let server = Server::builder().add_routes(registry::router().into());
    println!("ready");
    tokio::select! {
        result = axum::serve(http, api) => result?,
        result = server.serve_with_incoming(grpc) => result?,
    }
    Ok(())
}
