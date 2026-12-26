//! Test execution adapter using real sealed credentials, caller MACs, RPC
//! authentication and receipts. Only the isolated computations are fixtures.
//! Input here is the host projection, without the launcher's process frames.

use std::io::Read;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use anyhow::{Context, Result, ensure};
use galadril_execution_protocol::client::Client;
use galadril_execution_protocol::proto::execution_server::{
    Execution, ExecutionServer,
};
use galadril_execution_protocol::proto::{Demand, RunRequest, RunResponse};
use galadril_execution_protocol::sealed::{Permit, Scope};
use galadril_execution_protocol::{Key, authenticate, digest};
use galadril_vision::ArtifactDigest;
use galadril_vision::worker_service::{
    RuntimeDispatchError as Failure, ScientificRuntime,
};
use gol_linkage_fixture::TENANT;
use serde_json::{Map, Value, json};
use tokio::net::TcpListener;
use tokio::sync::oneshot;
use tokio::task::JoinHandle;
use tokio_stream::wrappers::TcpListenerStream;
use tonic::{Request, Response, Status};
use vision_orchestration::runtime::{WorkerInvocation, WorkerReply};

const CAPTURE: [u8; 32] = [0xaa; 32];
const REVIEW: [u8; 32] = [0xbb; 32];
const REQUEST: Demand = Demand {
    cpu_millis: 1000,
    memory_bytes: 4096,
    scratch_bytes: 0,
};

struct Endpoint {
    issuer: Key,
    caller: Key,
    publication: [u8; 32],
    calls: Mutex<Vec<String>>,
    denied: AtomicUsize,
}

impl Endpoint {
    fn compute(&self, request: RunRequest) -> Result<RunResponse> {
        let claim = request.claim.context("claim")?;
        ensure!(claim.service == "vision" && claim.tenant == TENANT);
        ensure!(
            claim.authorization_sha256 == self.publication &&
                claim.demand == Some(REQUEST)
        );
        let input: Map<String, Value> =
            serde_json::from_slice(&request.input)?;
        let data =
            input.get("data").and_then(Value::as_i64).context("data")?;
        let binding = input
            .get("plugin_binding")
            .and_then(Value::as_object)
            .context("binding")?;
        ensure!(
            input.len() == 3 && input.get("parameters") == Some(&json!({}))
        );
        ensure!(
            binding.len() == 4 &&
                binding.get("publication_sha256") ==
                    Some(&json!(hex::encode(self.publication)))
        );
        let id = binding
            .get("capability_id")
            .and_then(Value::as_str)
            .context("capability")?;
        let result = match id {
            "capture.algorithm.acquire"
                if claim.artifact_sha256 == CAPTURE =>
            {
                data.checked_add(1)
            },
            "review.algorithm.inspect" if claim.artifact_sha256 == REVIEW => {
                data.checked_mul(2)
            },
            _ => None,
        }
        .context("unexpected sealed execution")?;
        self.calls
            .lock()
            .map_err(|_| anyhow::anyhow!("call log"))?
            .push(id.to_owned());
        let reply = serde_json::to_vec(
            &json!({"type":"completed","output":{"proposal":result}}),
        )?;
        Ok(self.caller.receipt(&claim, REQUEST, reply))
    }
}

#[tonic::async_trait]
impl Execution for Endpoint {
    async fn run(
        &self,
        request: Request<RunRequest>,
    ) -> Result<Response<RunResponse>, Status> {
        let request = request.into_inner();
        if authenticate(&request, &self.issuer, &self.caller).is_err() {
            self.denied.fetch_add(1, Ordering::Relaxed);
            return Err(Status::permission_denied("invalid credentials"));
        }
        self.compute(request)
            .map(Response::new)
            .map_err(|_| Status::invalid_argument("invalid projection"))
    }
}

pub(super) struct Controller {
    endpoint: Arc<Endpoint>,
    shutdown: oneshot::Sender<()>,
    task: JoinHandle<Result<(), tonic::transport::Error>>,
}

impl Controller {
    pub(super) fn calls(&self) -> Result<Vec<String>> {
        Ok(self
            .endpoint
            .calls
            .lock()
            .map_err(|_| anyhow::anyhow!("call log"))?
            .clone())
    }

    pub(super) async fn stop(self) -> Result<()> {
        self.shutdown
            .send(())
            .map_err(|_| anyhow::anyhow!("endpoint stopped early"))?;
        self.task.await??;
        Ok(())
    }
}

pub(super) struct Runtime {
    client: Client,
    capture: Permit,
    review: Permit,
    publication: [u8; 32],
}

impl Runtime {
    async fn dispatch(
        &self,
        call: WorkerInvocation,
        approved: &ArtifactDigest,
    ) -> Result<WorkerReply> {
        let permit = match call.entrypoint.as_str() {
            "sample" => &self.capture,
            "decision" => &self.review,
            _ => anyhow::bail!("unexpected step"),
        };
        let tenant = call.affinity.tenant().as_str();
        let (cpu, memory) = call
            .requirements
            .native_limits()
            .context("non-native fixture")?;
        let demand = Demand {
            cpu_millis: u64::from(cpu),
            memory_bytes: memory,
            scratch_bytes: 0,
        };
        let artifact = hex::decode(approved.as_str())?
            .try_into()
            .map_err(|_| anyhow::anyhow!("artifact"))?;
        let input = serde_json::to_vec(&call.input)?;
        let grant = permit.bind(
            "vision",
            tenant,
            artifact,
            self.publication,
            demand,
            &input,
        )?;
        let reply = self.client.run(tenant, grant, input).await?;
        Ok(WorkerReply::from(serde_json::from_slice::<
            Map<String, Value>,
        >(&reply)?))
    }
}

impl ScientificRuntime for Runtime {
    async fn execute(
        &self,
        _: WorkerInvocation,
    ) -> Result<WorkerReply, Failure> {
        Err(Failure::Unavailable)
    }

    async fn execute_plugin(
        &self,
        call: WorkerInvocation,
        approved: &ArtifactDigest,
    ) -> Result<WorkerReply, Failure> {
        self.dispatch(call, approved)
            .await
            .map_err(|_| Failure::Unavailable)
    }
}

fn key(path: &Path) -> Result<Key> {
    let mut random = [0; 32];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut random)?;
    std::fs::write(path, random)?;
    Key::load(path)
}

fn approve(
    path: &Path,
    issuer: &Key,
    artifact: [u8; 32],
    publication: [u8; 32],
) -> Result<Permit> {
    let scope: Scope = serde_json::from_value(json!({
        "service":"vision","tenant":TENANT,"artifact":artifact,"authorization":publication,
        "cpu_millis":REQUEST.cpu_millis,"memory_bytes":REQUEST.memory_bytes,
        "expires_at_ms":u64::try_from(SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis())?+600_000,
    }))?;
    std::fs::write(path, serde_json::to_vec(&scope.approve(issuer)?)?)?;
    Permit::load(path)
}

pub(super) async fn start(definition: &[u8]) -> Result<(Runtime, Controller)> {
    let directory = tempfile::tempdir()?;
    let path = directory.path();
    let publication = digest(definition);
    let issuer = key(&path.join("issuer"))?;
    let caller = key(&path.join("caller"))?;
    let capture =
        approve(&path.join("capture"), &issuer, CAPTURE, publication)?;
    let review = approve(&path.join("review"), &issuer, REVIEW, publication)?;
    let forged = approve(
        &path.join("foreign"),
        &key(&path.join("other-issuer"))?,
        CAPTURE,
        publication,
    )?;
    ensure!(
        capture
            .bind(
                "vision",
                TENANT,
                CAPTURE,
                digest(b"other profile"),
                REQUEST,
                b"probe"
            )
            .is_err()
    );
    ensure!(
        capture
            .bind("vision", "other", CAPTURE, publication, REQUEST, b"probe")
            .is_err()
    );
    ensure!(
        capture
            .bind("vision", TENANT, REVIEW, publication, REQUEST, b"probe")
            .is_err()
    );

    let endpoint = Arc::new(Endpoint {
        issuer,
        caller,
        publication,
        calls: Mutex::default(),
        denied: AtomicUsize::new(0),
    });
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let address = format!("http://{}", listener.local_addr()?);
    let (shutdown, stopped) = oneshot::channel::<()>();
    let task = tokio::spawn(
        tonic::transport::Server::builder()
            .add_service(ExecutionServer::from_arc(Arc::clone(&endpoint)))
            .serve_with_incoming_shutdown(
                TcpListenerStream::new(listener),
                async move { drop(stopped.await) },
            ),
    );
    let client =
        Client::connect(&address, "vision", "sealed.v1", &path.join("caller"))
            .await?;
    let grant = forged.bind(
        "vision",
        TENANT,
        CAPTURE,
        publication,
        REQUEST,
        b"probe",
    )?;
    ensure!(client.run(TENANT, grant, b"probe".to_vec()).await.is_err());
    ensure!(endpoint.denied.load(Ordering::Relaxed) == 1);
    Ok((
        Runtime {
            client,
            capture,
            review,
            publication,
        },
        Controller {
            endpoint,
            shutdown,
            task,
        },
    ))
}
