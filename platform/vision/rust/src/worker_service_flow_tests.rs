use std::error::Error;
use std::io;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard};

use serde_json::json;
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;

use super::*;
use crate::gol::GatewayGolClient;
use crate::worker_service::tests::{
    command, observation, published_catalogue,
};

#[path = "worker_service_kafka_flow_tests.rs"]
mod kafka;

const TEST_ADMISSION: &str = "0123456789abcdef0123456789abcdef";
type TestError = Box<dyn Error + Send + Sync>;

#[derive(Default)]
struct State {
    permit: bool,
    completed: Option<Value>,
    token: Option<Uuid>,
    sink_effect_committed: bool,
    published: Vec<WorkerDestination>,
    calls: Vec<&'static str>,
}

#[derive(Default)]
struct Fixture {
    state: Mutex<State>,
    reject_result: AtomicBool,
}

impl Fixture {
    fn state(&self) -> Result<MutexGuard<'_, State>, LedgerError> {
        self.state.lock().map_err(|_| LedgerError::Storage)
    }

    fn gateway_response(&self, request: &Value) -> Result<Value, LedgerError> {
        let mut state = self.state()?;
        if request.get("lineage").is_some() {
            state.calls.push("resume");
            return Ok(json!({"admission": TEST_ADMISSION}));
        }
        assert_eq!(request.get("admission"), Some(&json!(TEST_ADMISSION)));
        assert_eq!(request.get("tenantId"), Some(&json!("tenant")));
        if let Some(effects) = request.get("effects").and_then(Value::as_array)
        {
            assert!(!state.permit);
            state.permit = true;
            state.calls.push("begin");
            let handoff =
                effects.first().and_then(|effect| effect.get("handoff"));
            let receipt = handoff.map(|_| "signed-successor");
            return Ok(
                json!({"allowed":true,"permit":"permit","receipts":[receipt]}),
            );
        }
        if request.get("completion").is_some() {
            assert!(state.permit);
            state.permit = false;
            state.calls.push("finish");
            return Ok(json!({"allowed":true}));
        }

        state.calls.push("open");
        Ok(json!({
            "contextId": "context", "generationId": "generation", "tenantId": "tenant",
            "symbols": [{"key":"mail::Document","kind":"entity"}],
        }))
    }
}

impl ExecutionLedger for &Fixture {
    async fn claim(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Claim, LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.calls.last(), Some(&"open"));
        state.calls.push("claim");

        if let Some(result) = &state.completed {
            return Ok(Claim::Completed(result.clone()));
        }
        let token = Uuid::new_v4();
        state.token = Some(token);
        Ok(Claim::Acquired(ExecutionLease {
            command: command.clone(),
            token,
            sink_effect_committed: state.sink_effect_committed,
        }))
    }

    async fn renew(&self, _: &ExecutionLease) -> Result<(), LedgerError> {
        Ok(())
    }

    async fn sink_effect_committed(
        &self,
        lease: &ExecutionLease,
    ) -> Result<bool, LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        state.calls.push("check_sink_commit");
        Ok(state.sink_effect_committed)
    }

    async fn complete(
        &self,
        _: ExecutionLease,
        result: &Value,
    ) -> Result<(), LedgerError> {
        let mut state = self.state()?;
        if result.get("step") == Some(&json!("sink")) {
            assert!(state.sink_effect_committed);
        } else {
            assert_eq!(state.calls.last(), Some(&"compute"));
        }
        state.calls.push("complete");
        state.completed = Some(result.clone());
        Ok(())
    }

    async fn fail(
        &self,
        _: ExecutionLease,
        _: ExecutionDiagnostic,
        _: FailureDisposition,
    ) -> Result<(), LedgerError> {
        Err(LedgerError::InvalidState)
    }

    async fn defer(
        &self,
        _: ExecutionLease,
        _: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        Err(LedgerError::InvalidState)
    }
}

impl ScientificRuntime for &Fixture {
    async fn execute(
        &self,
        affinity: Affinity,
        _: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, RuntimeDispatchError> {
        let mut state = self
            .state()
            .map_err(|_| RuntimeDispatchError::Unavailable)?;
        state.calls.push("compute");
        if entrypoint.as_str() == "sink" {
            assert_eq!(affinity.model().as_str(), "no-model");
            assert_eq!(
                input
                    .get("command")
                    .and_then(|command| command.get("admission")),
                Some(&json!(TEST_ADMISSION)),
            );
            assert_eq!(
                input
                    .get("execution_fence")
                    .and_then(|fence| fence.get("lease_token")),
                Some(&json!(state.token)),
            );
            assert!(input.get("admission").is_none());
            state.sink_effect_committed = true;
            return Err(RuntimeDispatchError::CessationUnconfirmed);
        }
        assert_eq!(entrypoint.as_str(), "embed");
        assert_eq!(input.get("admission"), Some(&json!(TEST_ADMISSION)));
        Ok(Map::from_iter([
            ("type".to_owned(), json!("completed")),
            (
                "output".to_owned(),
                Value::Object(observation(
                    "s3://lake/tenant/raw/file",
                    "tenant",
                )),
            ),
        ]))
    }
}

impl CommandPublisher for &Fixture {
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        let mut state = self.state().map_err(|_| BrokerFailure::Rejected)?;
        assert_eq!(scope.tenant_id(), "tenant");
        assert!(state.permit);
        assert!(event.payload.get("admission").is_none_or(Value::is_null));
        match event.destination {
            WorkerDestination::Results => {
                assert!(state.completed.is_some());
                if self.reject_result.swap(false, Ordering::Relaxed) {
                    return Err(BrokerFailure::Rejected);
                }
            },
            WorkerDestination::Commands(_) => {
                assert_eq!(
                    event.payload.get("lineage"),
                    Some(&json!("signed-successor"))
                );
            },
            _ => {},
        }

        state.published.push(event.destination);
        Ok(())
    }
}

#[tokio::test]
async fn broker_rejection_replays_the_committed_result_without_redispatch()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture.reject_result.store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let command =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let replay = PipelineCommand::decode(&serde_json::to_vec(&command)?)?;
        let lease = LeaseDuration::new(Duration::from_secs(30))?;
        let service = WorkerService::new(
            &fixture,
            &fixture,
            &fixture,
            gate,
            lease,
            Duration::from_secs(5),
        )?;

        let rejected = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await;
        assert!(matches!(
            rejected,
            Err(WorkerServiceError::Publish(GolPublishError::Broker { .. }))
        ));
        let outcome = service
            .handle(&catalogue, ResourceClass::Gpu, replay, &binding)
            .await?;
        assert_eq!(outcome, DeliveryOutcome::Replayed);

        let state = fixture.state()?;
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "compute")
                .count(),
            1
        );
        assert_eq!(
            state.calls.iter().filter(|&&call| call == "resume").count(),
            2
        );
        assert_eq!(
            state.published,
            [
                WorkerDestination::Lineage,
                WorkerDestination::Results,
                WorkerDestination::Lineage,
                WorkerDestination::Commands(ResourceClass::Cpu),
            ]
        );
        assert!(!state.permit);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn sink_lost_reply_recovers_a_fenced_commit_without_redispatch()
-> Result<(), TestError> {
    for already_committed in [false, true] {
        let fixture = Fixture::default();
        fixture.state()?.sink_effect_committed = already_committed;
        with_test_gateway(&fixture, |gate| async {
            let catalogue = published_catalogue()
                .map_err(|error| io::Error::other(error.to_string()))?;
            let template = command()
                .map_err(|error| io::Error::other(error.to_string()))?;
            let mut wire = serde_json::to_value(template)?;
            let envelope =
                wire.as_object_mut().ok_or("command envelope is missing")?;
            envelope.insert("step".to_owned(), json!("sink"));
            envelope.insert("step_type".to_owned(), json!("sink"));
            envelope.insert("resource_class".to_owned(), json!("cpu"));
            let payload = envelope
                .get_mut("payload")
                .and_then(Value::as_object_mut)
                .ok_or("payload is missing")?;
            payload.insert("data".to_owned(), json!([{"entity_id":"one"}]));
            let command =
                PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let binding = ScientificBinding::transactional_sink(
                command.identity().clone(),
                RuntimeName::try_from("sink")?,
                RuntimeName::try_from("approved-sink")?,
                Requirements::try_from(
                    vision_orchestration::wire::ResourceVector::new(
                        1_000, 1_024, 0, 0,
                    ),
                )?,
            );
            let service = WorkerService::new(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5),
            )?;
            let outcome = service
                .handle(&catalogue, ResourceClass::Cpu, command, &binding)
                .await?;
            assert_eq!(outcome, DeliveryOutcome::Completed);

            let state = fixture.state()?;
            assert!(state.sink_effect_committed);
            assert!(!state.permit);
            assert_eq!(
                state
                    .calls
                    .iter()
                    .filter(|&&call| call == "compute")
                    .count(),
                usize::from(!already_committed)
            );
            assert_eq!(
                state.calls.contains(&"check_sink_commit"),
                !already_committed
            );
            assert_eq!(
                state
                    .completed
                    .as_ref()
                    .and_then(|event| event.get("output"))
                    .and_then(|output| output.get("data")),
                Some(&json!({"persisted": true}))
            );
            assert_eq!(
                state.published,
                [
                    WorkerDestination::Lineage,
                    WorkerDestination::Results,
                    WorkerDestination::Lineage,
                ]
            );
            Ok(())
        })
        .await?;
    }
    Ok(())
}

async fn with_test_gateway<F, Application>(
    fixture: &Fixture,
    application: F,
) -> Result<(), TestError>
where
    F: FnOnce(GolPublicationGate) -> Application,
    Application: Future<Output = Result<(), TestError>>,
{
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let origin = format!("http://{}", listener.local_addr()?);
    let key_path = std::env::temp_dir()
        .join(format!("vision-fixture-{}.key", Uuid::new_v4()));
    std::fs::write(&key_path, [0; 32])?;
    let gate = GatewayGolClient::new(&origin, key_path.clone())
        .map(GolPublicationGate::new);
    let (close, shutdown) = oneshot::channel();

    let (application, server) = tokio::join!(
        async {
            let result = match gate {
                Ok(gate) => application(gate).await,
                Err(error) => Err(error.into()),
            };
            drop(close);
            result
        },
        serve_gateway(listener, fixture, shutdown),
    );
    std::fs::remove_file(key_path)?;
    server?;
    application
}

async fn serve_gateway(
    listener: TcpListener,
    fixture: &Fixture,
    mut shutdown: oneshot::Receiver<()>,
) -> Result<(), TestError> {
    loop {
        tokio::select! {
            _ = &mut shutdown => return Ok(()),
            accepted = listener.accept() => {
                let (stream, _) = accepted?;
                gateway_exchange(stream, fixture).await?;
            }
        }
    }
}

async fn gateway_exchange(
    stream: TcpStream,
    fixture: &Fixture,
) -> Result<(), TestError> {
    let mut stream = BufReader::new(stream);
    let mut size = None;
    loop {
        let mut line = String::new();
        if stream.read_line(&mut line).await? == 0 {
            return Err("incomplete test HTTP request".into());
        }
        if line == "\r\n" {
            break;
        }
        if let Some(length) =
            line.to_ascii_lowercase().strip_prefix("content-length:")
        {
            size = Some(length.trim().parse::<usize>()?);
        }
    }
    let size = size
        .filter(|size| *size <= 72 * 1024)
        .ok_or("invalid test HTTP body length")?;
    let mut body = vec![0; size];
    stream.read_exact(&mut body).await?;
    let response = fixture
        .gateway_response(&serde_json::from_slice(&body)?)?
        .to_string();
    let reply = format!(
        "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{response}",
        response.len(),
    );
    stream.get_mut().write_all(reply.as_bytes()).await?;
    Ok(())
}
