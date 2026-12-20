//! The mesh authenticates transport. Caller and Gateway MACs are independently
//! verified over the exact request, including the requested resource ceiling.
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use galadril_execution_protocol::proto::execution_server::{
    Execution, ExecutionServer,
};
use galadril_execution_protocol::proto::{
    Claim, Demand, RunRequest, RunResponse,
};
use galadril_execution_protocol::{Key, MAX_RPC, authenticate};
use tonic::{Request, Response, Status};
use uuid::Uuid;

use super::journal::{Denials, Journal, read};
use super::local::Local;
use crate::application::Control;
use crate::domain::{Budget, Policy, Ticket};

struct Endpoint {
    control: Arc<Control>,
    authority: Key,
    callers: BTreeMap<String, Key>,
}

impl TryFrom<&Claim> for Ticket {
    type Error = anyhow::Error;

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

fn denied() -> Status {
    Status::permission_denied("Execution denied")
}

#[tonic::async_trait]
impl Execution for Endpoint {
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

/// The same service may own several slots, but a key must never cross
/// identity boundaries or grant caller access to the issuer credential.
fn identities(
    keys: &Path,
    policy: &Policy,
) -> Result<(Key, BTreeMap<String, Key>)> {
    let authority = Key::load(&keys.join("authority"))?;
    let mut callers = BTreeMap::new();
    for slot in &policy.slots {
        if callers.contains_key(&slot.service) {
            continue;
        }
        let caller =
            Key::load(&keys.join(format!("caller-{}", slot.service)))?;
        authority.require_distinct(&caller)?;
        for other in callers.values() {
            caller.require_distinct(other)?;
        }
        callers.insert(slot.service.clone(), caller);
    }
    Ok((authority, callers))
}

pub(crate) async fn serve() -> Result<()> {
    let bind: SocketAddr = std::env::var("EXECUTION_BIND")?.parse()?;
    ensure!(
        bind.ip().is_loopback() ||
            std::env::var("EXECUTION_MESH").as_deref() == Ok("ambient"),
        "Private mesh required"
    );
    let policy: Policy = read(Path::new("/etc/execution/policy.json"))?;
    policy.validate()?;
    let (authority, callers) =
        identities(Path::new("/run/credentials"), &policy)?;
    let provisioner = Local("/run/slots".into());
    provisioner.ready(&policy.slots).await?;
    let (store, pending) =
        Journal::open(Path::new("/var/lib/execution"), policy)?;
    let store = Arc::new(store);
    let control = Arc::new(Control {
        revocation: Arc::new(Denials(
            "/etc/execution/revoked.json".into(),
            Arc::clone(&store),
        )),
        store,
        provisioner: Arc::new(provisioner),
    });
    for lease in pending {
        control.reconcile(&lease).await?;
    }
    let endpoint = Endpoint {
        control,
        authority,
        callers,
    };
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
        .serve(bind)
        .await?;
    Ok(())
}

#[cfg(test)]
mod tests;
