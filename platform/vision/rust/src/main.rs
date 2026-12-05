//! Vision command worker for operator-selected immutable inference
//! publications.
#![forbid(unsafe_code)]

mod worker_config;

use std::collections::HashMap;
use std::env;
use std::error::Error;
use std::path::PathBuf;
use std::time::Duration;

use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
use galadril_vision::gol::{GatewayGolClient, GolPublicationGate};
use galadril_vision::ingress_kafka::{IngressKafka, TrustedSchemas};
use galadril_vision::kafka::{
    BrokerError, BrokerTarget, KafkaPublisher, VisionKafka,
};
use galadril_vision::ledger::LeaseDuration;
use galadril_vision::ledger_postgres::PostgresExecutionLedger;
use galadril_vision::publication::{
    PublicationCatalog, PublicationId, ResourceClass, StepKind,
};
use galadril_vision::publication_registry::RegistryPublications;
use galadril_vision::worker_service::{
    BrokerFailure, CommandPublisher, RuntimeDispatchError, ScientificBinding,
    ScientificRuntime, WorkerDestination, WorkerPublication, WorkerService,
    WorkerServiceError,
};
use serde_json::{Map, Value};
use tokio::signal::unix::{SignalKind, signal};
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;
use vision_orchestration::pool::LocalOrchestrator;
use vision_orchestration::ray::{DriverExit, RayOrchestrator};
use vision_orchestration::supervisor::{Affinity, Supervisor};
use vision_orchestration::wire::{Requirements, RuntimeName};

use crate::worker_config::{
    ConfigurationError, IngressConfig, RuntimeMode, VisionConfig, WorkerConfig,
};

type RunResult<T = ()> = Result<T, Box<dyn Error + Send + Sync>>;

const INFERENCE_LANE: ResourceClass = ResourceClass::Gpu;

#[tokio::main]
async fn main() -> RunResult {
    let path = config_argument()?;
    let settings = VisionConfig::load(&path)?;
    let telemetry = TelemetryConfig::Binary {
        name: "galadril-vision",
        version: env!("CARGO_PKG_VERSION"),
    }
    .configure()?;

    let result = match settings {
        VisionConfig::Worker(settings) => run_worker(*settings).await,
        VisionConfig::Ingress(settings) => run_ingress(settings).await,
    };
    let telemetry_result = telemetry.shutdown();
    if result.is_err() && telemetry_result.is_err() {
        tracing::warn!(
            event.name = "telemetry.shutdown.failed",
            "telemetry shutdown failed after Vision stopped"
        );
    }

    result.and(telemetry_result.map_err(Into::into))
}

fn config_argument() -> Result<PathBuf, ConfigurationError> {
    let mut args = env::args_os().skip(1);
    let path = args.next().ok_or(ConfigurationError::Arguments)?;
    if args.next().is_some() {
        return Err(ConfigurationError::Arguments);
    }

    Ok(PathBuf::from(path))
}

async fn run_worker(settings: WorkerConfig) -> RunResult {
    let database_url = env::var("VISION_DATABASE_URL")
        .map_err(|_| ConfigurationError::DatabaseCredential)?;
    let identity = settings.publication.identity()?;
    let registry = RegistryPublications::new(
        galadril_registry::grpc::registry_client(&settings.registry_endpoint)?,
    );
    let catalogue = PublicationCatalog::new(
        registry.published(identity.tenant_id()).await?,
    )?;
    let Some(step) = catalogue
        .get(&identity)
        .and_then(|route| route.step(settings.publication.step.as_str()))
        .filter(|step| step.kind() == StepKind::Inference)
    else {
        return Err(ConfigurationError::Publication.into());
    };
    if step.model().is_none() {
        return Err(ConfigurationError::Publication.into());
    }

    let lease_duration = Duration::from_secs(settings.lease_seconds.get());
    let lease = LeaseDuration::new(lease_duration)?;
    let renew = Duration::from_secs(settings.renew_seconds.get());
    if renew > lease_duration / 2 {
        return Err(WorkerServiceError::InvalidRenewal.into());
    }

    let gate = GolPublicationGate::new(GatewayGolClient::new(
        &settings.gateway_origin,
        settings.gateway_key_file,
    )?);
    let ledger = PostgresExecutionLedger::connect(
        &database_url,
        settings.database_connections,
        lease,
    )
    .await?;
    let broker = VisionKafka::connect(
        &settings.brokers,
        &settings.consumer_group,
        INFERENCE_LANE,
    )?;
    let publisher =
        WorkerPublisher(KafkaPublisher::connect(&settings.brokers)?);
    let binding = ScientificBinding::new(
        identity,
        settings.publication.step,
        settings.publication.profile.clone(),
        settings.publication.resources,
    );

    let mode = settings.runtime.mode;
    let (profile, policy, limits) = settings.runtime.profile()?;
    let runtime = match mode {
        RuntimeMode::Local => Runtime::Local(LocalOrchestrator::start(
            Supervisor::new(
                limits.capacity,
                limits.tenant_capacity,
                limits.worker_limit,
            ),
            HashMap::from([(settings.publication.profile, profile)]),
            policy,
        )?),
        RuntimeMode::RayManaged | RuntimeMode::Distributed => {
            let mode_arg = match mode {
                RuntimeMode::RayManaged => "managed",
                _ => "distributed",
            };
            let mut command = profile.command();
            command.args(["--mode", mode_arg]);
            Runtime::Ray(RayOrchestrator::spawn(command, limits)?)
        },
    };
    let service =
        WorkerService::new(ledger, runtime, publisher, gate, lease, renew)?;
    let result = consume(&broker, &service, &catalogue, &binding).await;
    let stop = service.into_runtime().shutdown().await;
    result.and(stop)
}

async fn consume(
    broker: &VisionKafka,
    service: &WorkerService<
        PostgresExecutionLedger,
        impl ScientificRuntime,
        WorkerPublisher,
    >,
    catalogue: &PublicationCatalog,
    binding: &ScientificBinding,
) -> RunResult {
    let mut terminate = signal(SignalKind::terminate())?;
    let interrupt = tokio::signal::ctrl_c();
    tokio::pin!(interrupt);
    tracing::info!(
        event.name = "service.ready",
        "Vision inference command worker ready"
    );

    loop {
        let delivery = tokio::select! {
            biased;
            _ = terminate.recv() => return Ok(()),
            result = &mut interrupt => return result.map_err(Into::into),
            message = broker.receive() => message?,
        };

        let command = delivery.decode()?;
        let span = tracing::info_span!("vision.command.consume");
        if span.set_parent(delivery.trace_context()).is_err() {
            tracing::debug!(event.name = "vision.trace.parent.unavailable");
        }
        service
            .handle(catalogue, INFERENCE_LANE, command, binding)
            .instrument(span)
            .await?;
        broker.acknowledge(delivery)?;
    }
}

struct WorkerPublisher(KafkaPublisher);

impl CommandPublisher for WorkerPublisher {
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        let target = match event.destination {
            WorkerDestination::Commands(resource) => {
                BrokerTarget::Command(resource)
            },
            WorkerDestination::Results => BrokerTarget::Result,
            WorkerDestination::Lineage => BrokerTarget::Lineage,
            WorkerDestination::DeadLetter => BrokerTarget::DeadLetter,
        };
        self.0
            .publish_scoped(
                scope,
                target,
                event.key,
                event.correlation_id,
                &event.payload,
            )
            .await
            .map_err(|error| match error {
                BrokerError::DeliveryUnconfirmed => BrokerFailure::Unconfirmed,
                _ => BrokerFailure::Rejected,
            })
    }
}

enum Runtime {
    Local(LocalOrchestrator),
    Ray(RayOrchestrator),
}

impl Runtime {
    async fn shutdown(&mut self) -> RunResult {
        match self {
            Self::Local(runtime) => Ok(runtime.shutdown().await?),
            Self::Ray(runtime) => {
                let report = runtime.shutdown().await?;
                if !report.unconfirmed_workers().is_empty() ||
                    report.driver_exit() != DriverExit::Graceful
                {
                    return Err(ConfigurationError::UnconfirmedShutdown.into());
                }

                Ok(())
            },
        }
    }
}

impl ScientificRuntime for Runtime {
    async fn execute(
        &self,
        affinity: Affinity,
        requirements: Requirements,
        entrypoint: RuntimeName,
        input: Map<String, Value>,
    ) -> Result<Map<String, Value>, RuntimeDispatchError> {
        match self {
            Self::Local(runtime) => {
                ScientificRuntime::execute(
                    runtime,
                    affinity,
                    requirements,
                    entrypoint,
                    input,
                )
                .await
            },
            Self::Ray(runtime) => runtime
                .execute(affinity, requirements, entrypoint, input)
                .await
                .map_err(|error| {
                    if error.cessation_confirmed() {
                        return RuntimeDispatchError::Unavailable;
                    }

                    RuntimeDispatchError::CessationUnconfirmed
                }),
        }
    }
}

async fn run_ingress(settings: IngressConfig) -> RunResult {
    let registry = RegistryPublications::new(
        galadril_registry::grpc::registry_client(&settings.registry_endpoint)?,
    );
    let schemas = TrustedSchemas::packaged(&settings.schema_directory)?;
    let source = IngressKafka::connect(
        &settings.brokers,
        &settings.consumer_group,
        &settings.schema_registry,
        schemas,
        settings.schema_capacity,
    )?;
    let gate = GolPublicationGate::new(GatewayGolClient::new(
        &settings.gateway_origin,
        settings.gateway_key_file,
    )?);
    let publisher = KafkaPublisher::connect(&settings.brokers)?;
    let mut publications =
        registry.snapshot(settings.tenants.as_deref()).await?;
    let mut subscribed = source.subscribe(&publications)?;

    let mut terminate = signal(SignalKind::terminate())?;
    let interrupt = tokio::signal::ctrl_c();
    tokio::pin!(interrupt);
    let period = Duration::from_secs(5);
    let mut refresh =
        tokio::time::interval_at(tokio::time::Instant::now() + period, period);
    refresh.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    tracing::info!(
        event.name = "service.ready",
        "Vision source ingress ready"
    );

    loop {
        tokio::select! {
            biased;
            _ = terminate.recv() => return Ok(()),
            result = &mut interrupt => return result.map_err(Into::into),
            _ = refresh.tick() => {
                match registry.snapshot(settings.tenants.as_deref()).await {
                    Ok(snapshot) => {
                        subscribed = source.subscribe(&snapshot)?;
                        publications = snapshot;
                    }
                    Err(_) => tracing::warn!(event.name = "vision.publication.discovery.unavailable"),
                }
            }
            delivery = source.receive(), if subscribed => {
                source.dispatch(delivery?, &publications, &gate, &publisher).await?;
            }
        }
    }
}
