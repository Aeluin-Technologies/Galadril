//! The mesh authenticates transport. Caller and Gateway MACs are independently
//! verified over the exact request, including the requested resource ceiling.
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::{Context, Result};
use galadril_execution_protocol::proto::execution_server::{
    Execution, ExecutionServer,
};
use galadril_execution_protocol::proto::{
    Claim, Demand, RunRequest, RunResponse,
};
use galadril_execution_protocol::{Key, MAX_RPC, authenticate};
use tonic::{Request, Response, Status};
use uuid::Uuid;

use crate::application::Control;
use crate::domain::{Budget, Ticket};

struct Endpoint {
    control: Arc<Control>,
    authority: Key,
    callers: BTreeMap<String, Key>,
}

impl TryFrom<&Claim> for Ticket {
    type Error = anyhow::Error;

    /// Parse wire identifiers and fixed-size digests before touching the
    /// ledger.
    fn try_from(claim: &Claim) -> Result<Self> {
        let demand = claim.demand.context("Missing demand")?;
        Ok(Self {
            id: Uuid::from_slice(&claim.operation_id)?,
            service: claim.service.clone(),
            tenant: claim.tenant.clone(),
            profile: claim.profile.as_str().try_into()?,
            artifact: claim.artifact_sha256.as_slice().try_into()?,
            authorization: claim.authorization_sha256.as_slice().try_into()?,
            input: claim.input_sha256.as_slice().try_into()?,
            demand: Budget {
                cpu_millis: demand.cpu_millis,
                memory_bytes: demand.memory_bytes,
                scratch_bytes: demand.scratch_bytes,
            },
            expires: claim.expires_at_ms,
        })
    }
}

/// Collapse authentication and decoding failures into one public status.
fn denied() -> Status {
    Status::permission_denied("Execution denied")
}

#[tonic::async_trait]
impl Execution for Endpoint {
    /// Authenticate both roles and return a receipt only after reconciliation.
    #[tracing::instrument(name = "execution.run", skip_all)]
    async fn run(
        &self,
        request: Request<RunRequest>,
    ) -> Result<Response<RunResponse>, Status> {
        let start = Instant::now();
        let request = request.into_inner();
        let claim = request.claim.as_ref().ok_or_else(denied)?;
        if claim.service.len() > 128 ||
            claim.tenant.len() > 128 ||
            claim.profile.len() > 128 ||
            claim.input_sha256.len() != 32 ||
            request.input.is_empty()
        {
            return Err(denied());
        }
        let caller = self.callers.get(&claim.service).ok_or_else(denied)?;
        let ticket = Ticket::try_from(claim).map_err(|_| denied())?;
        authenticate(&request, &self.authority, caller)
            .map_err(|_| denied())?;
        let result = self.control.run(ticket, request.input).await;
        tracing::info!(
            event.name = "execution.finished",
            success = result.is_ok(),
            elapsed_ms = start.elapsed().as_millis()
        );
        let frame = result.map_err(|_| {
            Status::failed_precondition("Execution unavailable")
        })?;
        let grant = Demand {
            cpu_millis: frame.granted.cpu_millis,
            memory_bytes: frame.granted.memory_bytes,
            scratch_bytes: frame.granted.scratch_bytes,
        };
        Ok(Response::new(caller.receipt(claim, grant, frame.output)))
    }
}

/// Serve bounded authenticated requests for one already recovered controller.
pub(crate) async fn serve(
    bind: SocketAddr,
    control: Arc<Control>,
    authority: Key,
    callers: BTreeMap<String, Key>,
) -> Result<()> {
    let endpoint = Endpoint {
        control,
        authority,
        callers,
    };
    router(endpoint).serve(bind).await?;
    Ok(())
}

type RequestLimits = tower::layer::util::Stack<
    tower::limit::GlobalConcurrencyLimitLayer,
    tower::layer::util::Identity,
>;

/// Use the same message and concurrency ceilings for every listener.
fn router(
    endpoint: Endpoint,
) -> tonic::transport::server::Router<RequestLimits> {
    tonic::transport::Server::builder()
        .concurrency_limit_per_connection(4)
        .max_concurrent_streams(4)
        .layer(tower::limit::GlobalConcurrencyLimitLayer::new(8))
        .timeout(Duration::from_secs(125))
        .add_service(
            ExecutionServer::new(endpoint)
                .max_decoding_message_size(MAX_RPC)
                .max_encoding_message_size(MAX_RPC),
        )
}

#[cfg(test)]
mod tests;
