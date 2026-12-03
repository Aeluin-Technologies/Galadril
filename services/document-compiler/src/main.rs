//! One trusted API runtime owns durable admission and isolated worker
//! supervision.

#![forbid(
    clippy::missing_errors_doc,
    clippy::missing_panics_doc,
    clippy::missing_safety_doc
)]

use std::future::Future;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use document_compiler::adapters::gateway::Gateway;
use document_compiler::adapters::objects::S3Objects;
use document_compiler::adapters::queue::{Queue, QueueHandle};
use document_compiler::adapters::sandbox::ProcessSandbox;
use document_compiler::application::Compiler;
use document_compiler::grpc::CompilerGrpc;
use galadril_document_compiler::domain::MAX_PDF_BYTES;
use galadril_document_compiler::proto::document_compiler_server::DocumentCompilerServer;
use galadril_telemetry::{ConfigureTelemetry, TelemetryConfig};
use tokio::sync::watch;
use tokio::task::JoinHandle;
use tokio::time::{Instant, timeout_at};
use tonic::transport::server::TcpIncoming;

const DRAIN_LIMIT: Duration = Duration::from_secs(30);

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.as_slice() == ["--check-ready"] {
        return check_ready().await;
    }
    if args.as_slice() == ["--prepare-state"] {
        use std::os::unix::fs::PermissionsExt;
        let directory = "/var/lib/document-compiler";
        std::fs::create_dir_all(directory)?;
        // Set permissions before relinquishing ownership; repeated
        // initialization needs only CAP_CHOWN rather than authority to
        // override file ownership.
        if std::fs::metadata(directory)?.permissions().mode() & 0o777 != 0o700
        {
            std::fs::set_permissions(
                directory,
                std::fs::Permissions::from_mode(0o700),
            )?;
        }
        std::os::unix::fs::chown(directory, Some(1000), Some(1000))?;
        return Ok(());
    }
    ensure!(args.is_empty(), "Unsupported compiler arguments");

    let telemetry = TelemetryConfig::Binary {
        name: "galadril-document-compiler",
        version: env!("CARGO_PKG_VERSION"),
    }
    .configure()?;
    let result = serve().await;
    let flushed = telemetry.shutdown();
    if result.is_err() && flushed.is_err() {
        tracing::warn!(
            event.name = "document_compiler.telemetry.shutdown_failed"
        );
    }
    result.and(flushed)
}

/// Check the existing private health service without initializing application
/// clients.
async fn check_ready() -> Result<()> {
    use tonic::server::NamedService;
    use tonic_health::pb::HealthCheckRequest;
    use tonic_health::pb::health_check_response::ServingStatus;
    use tonic_health::pb::health_client::HealthClient;

    let bind: SocketAddr = std::env::var("DOCUMENT_COMPILER_BIND")
        .unwrap_or_else(|_| "127.0.0.1:50057".into())
        .parse()?;
    tokio::time::timeout(Duration::from_secs(3), async {
        let channel =
            tonic::transport::Endpoint::from_shared(format!("http://{bind}"))?
                .connect()
                .await?;
        let mut client = HealthClient::new(channel);
        let response = client
            .check(HealthCheckRequest {
                service: DocumentCompilerServer::<CompilerGrpc>::NAME.into(),
            })
            .await?
            .into_inner();
        ensure!(
            response.status == ServingStatus::Serving as i32,
            "Compiler is not ready"
        );
        Ok::<(), anyhow::Error>(())
    })
    .await?
}

async fn serve() -> Result<()> {
    let bind: SocketAddr = std::env::var("DOCUMENT_COMPILER_BIND")
        .unwrap_or_else(|_| "127.0.0.1:50057".into())
        .parse()?;
    let mode = std::env::var("DOCUMENT_COMPILER_PROXY_MODE")
        .unwrap_or_else(|_| "sidecar".into());
    ensure!(
        matches!(mode.as_str(), "sidecar" | "ambient") &&
            (bind.ip().is_loopback() || mode == "ambient"),
        "Compiler must be behind the workload proxy"
    );
    let endpoint = std::env::var("DOCUMENT_COMPILER_S3_ENDPOINT")?;
    let access = std::env::var("DOCUMENT_COMPILER_S3_ACCESS_KEY")?;
    let secret = std::env::var("DOCUMENT_COMPILER_S3_SECRET_KEY")?;
    let config = aws_config::defaults(aws_config::BehaviorVersion::latest())
        .endpoint_url(endpoint)
        .region(aws_config::Region::new(
            std::env::var("DOCUMENT_COMPILER_S3_REGION")
                .unwrap_or_else(|_| "us-east-1".into()),
        ))
        .credentials_provider(aws_sdk_s3::config::Credentials::new(
            access,
            secret,
            None,
            None,
            "document-compiler",
        ))
        .load()
        .await;
    let client = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::from(&config)
            .force_path_style(true)
            .build(),
    );
    let objects = Arc::new(S3Objects::new(
        client,
        std::env::var("DOCUMENT_COMPILER_S3_BUCKET")?,
    )?);
    objects.probe().await?;
    let sandbox = Arc::new(
        ProcessSandbox::new(
            PathBuf::from(std::env::var("DOCUMENT_COMPILER_WORKER_ROOTFS")?),
            PathBuf::from(
                std::env::var("DOCUMENT_COMPILER_WORKER_STATE")
                    .unwrap_or_else(|_| {
                        "/run/document-compiler-state/jobs".into()
                    }),
            ),
        )
        .await?,
    );
    let queue_path = PathBuf::from(
        std::env::var("DOCUMENT_COMPILER_QUEUE_PATH")
            .unwrap_or_else(|_| "/var/lib/document-compiler/queue.db".into()),
    );
    let queue = Arc::new(QueueHandle::new(
        tokio::task::spawn_blocking(move || Queue::open(queue_path)).await??,
    ));
    let compiler = Arc::new(Compiler::new(
        queue,
        objects,
        Arc::new(Gateway::new(&std::env::var(
            "DOCUMENT_COMPILER_GATEWAY_ENDPOINT",
        )?)?),
        sandbox,
    ));
    let shutdown = termination_signal()?;
    let incoming = TcpIncoming::bind(bind)
        .context("Compiler gRPC listener unavailable")?
        .with_nodelay(Some(true));
    let (stopping, receiver) = watch::channel(false);
    let executor = tokio::spawn(Arc::clone(&compiler).run(receiver.clone()));
    let (health, health_service) = tonic_health::server::health_reporter();
    health
        .set_serving::<DocumentCompilerServer<CompilerGrpc>>()
        .await;
    tracing::info!(event.name = "document_compiler.listening", %bind);
    let server = tonic::transport::Server::builder()
        .concurrency_limit_per_connection(32)
        .add_service(health_service)
        .add_service(
            DocumentCompilerServer::new(CompilerGrpc(compiler))
                .max_decoding_message_size(MAX_PDF_BYTES)
                .max_encoding_message_size(MAX_PDF_BYTES + 1024),
        )
        .serve_with_incoming_shutdown(incoming, wait_until_stopping(receiver));
    supervise(server, executor, stopping, shutdown, DRAIN_LIMIT).await
}

fn termination_signal() -> Result<impl Future<Output = Result<()>>> {
    use tokio::signal::unix::{SignalKind, signal};

    let mut terminate = signal(SignalKind::terminate())
        .context("Compiler SIGTERM registration failed")?;
    let mut interrupt = signal(SignalKind::interrupt())
        .context("Compiler SIGINT registration failed")?;
    Ok(async move {
        tokio::select! {
            outcome = terminate.recv() => outcome.context("Compiler SIGTERM handler closed"),
            outcome = interrupt.recv() => outcome.context("Compiler SIGINT handler closed"),
        }
    })
}

async fn wait_until_stopping(mut receiver: watch::Receiver<bool>) {
    drop(receiver.wait_for(|requested| *requested).await);
}

async fn supervise(
    server: impl Future<Output = Result<(), tonic::transport::Error>>,
    mut executor: JoinHandle<Result<()>>,
    stopping: watch::Sender<bool>,
    shutdown: impl Future<Output = Result<()>>,
    drain_limit: Duration,
) -> Result<()> {
    enum Finished {
        Grpc,
        Executor,
        Signal,
    }

    tokio::pin!(server);
    let (finished, result) = tokio::select! {
        biased;
        result = &mut server => (Finished::Grpc, result.context("Compiler gRPC failed")),
        result = &mut executor => {
            let failure = result
                .context("Compilation executor task failed")
                .and_then(std::convert::identity)
                .and(Err(anyhow::anyhow!("Compilation executor stopped unexpectedly")));
            (Finished::Executor, failure)
        },
        result = shutdown => (Finished::Signal, result),
    };

    let deadline = Instant::now() + drain_limit;
    // Close admission and stop taking durable leases under the same deadline.
    stopping.send_replace(true);
    let grpc = async {
        if matches!(finished, Finished::Grpc) {
            return Ok(());
        }
        timeout_at(deadline, server)
            .await
            .context("Compiler gRPC drain deadline exceeded")?
            .context("Compiler gRPC failed")
    };
    let worker = async {
        if matches!(finished, Finished::Executor) {
            return Ok(());
        }
        match timeout_at(deadline, &mut executor).await {
            Ok(result) => result
                .context("Compilation executor task failed")?
                .context("Compilation executor shutdown failed"),
            Err(error) => {
                executor.abort();
                Err(error).context("Compiler worker drain deadline exceeded")
            },
        }
    };
    let (grpc, worker) = tokio::join!(grpc, worker);
    if (result.is_err() && (grpc.is_err() || worker.is_err())) ||
        (grpc.is_err() && worker.is_err())
    {
        tracing::warn!(
            event.name = "document_compiler.shutdown.secondary_failure"
        );
    }
    result.and(grpc).and(worker)
}

#[cfg(test)]
mod tests {
    use tokio::sync::oneshot;
    use tokio::time::timeout;
    use tonic::server::NamedService as _;
    use tonic::transport::Server;
    use tonic_health::pb::HealthCheckRequest;
    use tonic_health::pb::health_check_response::ServingStatus;
    use tonic_health::pb::health_client::HealthClient;

    use super::*;

    const TEST_WINDOW: Duration = Duration::from_secs(3);
    const TEST_DRAIN_LIMIT: Duration = Duration::from_millis(50);

    struct WorkerExit(Option<oneshot::Sender<()>>);

    impl Drop for WorkerExit {
        fn drop(&mut self) {
            if let Some(observer) = self.0.take() {
                let _observer_dropped = observer.send(()).is_err();
            }
        }
    }

    #[tokio::test]
    async fn an_open_health_watch_cannot_hold_the_compiler_shutdown()
    -> Result<()> {
        let incoming = TcpIncoming::bind("127.0.0.1:0".parse()?)?;
        let address = incoming.local_addr()?;
        let (health, service) = tonic_health::server::health_reporter();
        let name = DocumentCompilerServer::<CompilerGrpc>::NAME;
        health
            .set_serving::<DocumentCompilerServer<CompilerGrpc>>()
            .await;
        let (stopping, receiver) = watch::channel(false);
        let server = Server::builder()
            .add_service(service)
            .serve_with_incoming_shutdown(
                incoming,
                wait_until_stopping(receiver.clone()),
            );
        let (worker_left, joined) = oneshot::channel();
        let executor = tokio::spawn(async move {
            wait_until_stopping(receiver).await;
            worker_left
                .send(())
                .map_err(|()| anyhow::anyhow!("Worker observer closed"))
        });
        let (stop, requested) = oneshot::channel();
        let serving = tokio::spawn(supervise(
            server,
            executor,
            stopping,
            async { requested.await.context("Shutdown signal lost") },
            TEST_DRAIN_LIMIT,
        ));

        let channel = timeout(
            TEST_WINDOW,
            tonic::transport::Endpoint::from_shared(format!(
                "http://{address}"
            ))?
            .connect(),
        )
        .await??;
        let mut client = HealthClient::new(channel);
        let mut watch_response = timeout(
            TEST_WINDOW,
            client.watch(HealthCheckRequest {
                service: name.into(),
            }),
        )
        .await??
        .into_inner();
        let initial = timeout(TEST_WINDOW, watch_response.message())
            .await??
            .context("Missing health response")?;
        assert_eq!(initial.status, ServingStatus::Serving as i32);

        stop.send(()).map_err(|()| {
            anyhow::anyhow!("Compiler stopped before shutdown")
        })?;
        timeout(TEST_WINDOW, joined).await??;
        let error = timeout(TEST_WINDOW, serving)
            .await??
            .err()
            .context("Open Health Watch concealed the drain timeout")?;
        assert_eq!(error.to_string(), "Compiler gRPC drain deadline exceeded");
        assert!(tokio::net::TcpStream::connect(address).await.is_err());
        drop(watch_response);
        Ok(())
    }

    #[tokio::test]
    async fn a_worker_which_misses_the_drain_deadline_is_cancelled()
    -> Result<()> {
        let (stopping, receiver) = watch::channel(false);
        let (retired, worker_exit) = oneshot::channel();
        let (entered, worker_started) = oneshot::channel();
        let listener_stop = receiver.clone();
        let server = async {
            wait_until_stopping(listener_stop).await;
            Ok(())
        };
        let executor = tokio::spawn(async move {
            let _retired = WorkerExit(Some(retired));
            entered.send(()).map_err(|()| {
                anyhow::anyhow!("Worker startup observer closed")
            })?;
            wait_until_stopping(receiver).await;
            std::future::pending::<Result<()>>().await
        });
        timeout(TEST_WINDOW, worker_started).await??;

        let error = timeout(
            TEST_WINDOW,
            supervise(
                server,
                executor,
                stopping,
                std::future::ready(Ok(())),
                TEST_DRAIN_LIMIT,
            ),
        )
        .await?
        .err()
        .context("Unstopped worker concealed the drain timeout")?;
        assert_eq!(
            error.to_string(),
            "Compiler worker drain deadline exceeded"
        );
        timeout(TEST_WINDOW, worker_exit).await??;
        Ok(())
    }

    #[tokio::test]
    async fn worker_cleanup_does_not_replace_the_grpc_failure() -> Result<()> {
        let occupied = TcpIncoming::bind("127.0.0.1:0".parse()?)?;
        let (_health, service) = tonic_health::server::health_reporter();
        let server =
            Server::builder().add_service(service).serve_with_shutdown(
                occupied.local_addr()?,
                std::future::pending(),
            );
        let (stopping, receiver) = watch::channel(false);
        let executor = tokio::spawn(async move {
            wait_until_stopping(receiver).await;
            anyhow::bail!("Synthetic executor cleanup failure");
        });

        let error = supervise(
            server,
            executor,
            stopping,
            std::future::pending(),
            TEST_WINDOW,
        )
        .await
        .err()
        .context("Compiler gRPC bind failure was lost")?;
        assert_eq!(error.to_string(), "Compiler gRPC failed");
        Ok(())
    }
}
