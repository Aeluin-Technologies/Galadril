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
    Publication, PublicationCatalog, PublicationId, ResourceClass, StepKind,
};
use galadril_vision::publication_registry::RegistryPublications;
use galadril_vision::worker_service::{
    BrokerFailure, CommandPublisher, NativeBinding, RuntimeDispatchError,
    ScientificBinding, ScientificRuntime, WorkerBinding, WorkerDestination,
    WorkerPublication, WorkerService, WorkerServiceError,
};
use serde_json::{Map, Value};
use tokio::signal::unix::{SignalKind, signal};
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;
use vision_orchestration::pool::LocalOrchestrator;
use vision_orchestration::ray::{DriverExit, RayError, RayOrchestrator};
use vision_orchestration::supervisor::{Affinity, LifecycleError, Supervisor};
use vision_orchestration::wire::{Requirements, RuntimeName};

use crate::worker_config::{
    ConfigurationError, IngressConfig, PublicationConfig, RuntimeConfig,
    RuntimeMode, VisionConfig, WorkerConfig,
};

type RunResult<T = ()> = Result<T, Box<dyn Error + Send + Sync>>;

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
    let publication = catalogue
        .get(&identity)
        .ok_or(ConfigurationError::Publication)?;
    let (binding, lane) = binding(publication, settings.publication)?;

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
        lane,
    )?;
    let publisher =
        WorkerPublisher(KafkaPublisher::connect(&settings.brokers)?);
    let runtime = match &binding {
        ConfiguredBinding::Scientific { profile, .. } => Runtime::start(
            settings.runtime.ok_or(ConfigurationError::Runtime)?,
            profile.clone(),
        )?,
        ConfiguredBinding::Native(_) => Runtime::Native,
    };
    let service =
        WorkerService::new(ledger, runtime, publisher, gate, lease, renew)?;
    let result =
        consume(&broker, &service, &catalogue, lane, binding.as_ref()).await;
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
    lane: ResourceClass,
    binding: WorkerBinding<'_>,
) -> RunResult {
    let mut terminate = signal(SignalKind::terminate())?;
    let interrupt = tokio::signal::ctrl_c();
    tokio::pin!(interrupt);
    tracing::info!(
        event.name = "service.ready",
        "Vision command worker ready"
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
            .handle(catalogue, lane, command, binding)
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

enum ConfiguredBinding {
    Native(NativeBinding),
    Scientific {
        profile: RuntimeName,
        binding: ScientificBinding,
    },
}

impl ConfiguredBinding {
    const fn as_ref(&self) -> WorkerBinding<'_> {
        match self {
            Self::Native(binding) => WorkerBinding::Native(binding),
            Self::Scientific { binding, .. } => {
                WorkerBinding::Scientific(binding)
            },
        }
    }
}

fn binding(
    publication: &Publication,
    config: PublicationConfig,
) -> RunResult<(ConfiguredBinding, ResourceClass)> {
    let step = publication
        .step(config.step.as_str())
        .ok_or(ConfigurationError::Publication)?;
    let kind = step.kind();
    let lane = kind.resource_class();
    if matches!(kind, StepKind::Forward | StepKind::Filter) {
        let binding =
            NativeBinding::compile(publication, config.step.as_str())?;
        return Ok((ConfiguredBinding::Native(binding), lane));
    }

    let profile = config.profile.ok_or(ConfigurationError::Runtime)?;
    let resources = config.resources.ok_or(ConfigurationError::Runtime)?;
    let identity = publication.identity().clone();
    let binding = match kind {
        StepKind::Inference if step.model().is_some() => {
            ScientificBinding::new(
                identity,
                config.step,
                profile.clone(),
                resources,
            )
        },
        StepKind::Resolve if step.capability_id().is_none() => {
            ScientificBinding::read_only_resolution(
                identity,
                config.step,
                profile.clone(),
                resources,
            )
        },
        _ => return Err(ConfigurationError::Publication.into()),
    };

    Ok((ConfiguredBinding::Scientific { profile, binding }, lane))
}

enum Runtime {
    Native,
    Local(LocalOrchestrator),
    Ray(RayOrchestrator),
}

impl Runtime {
    fn start(settings: RuntimeConfig, name: RuntimeName) -> RunResult<Self> {
        let mode = settings.mode;
        let (profile, policy, limits) = settings.profile()?;
        let ray_mode = match mode {
            RuntimeMode::Local => {
                let supervisor = Supervisor::new(
                    limits.capacity,
                    limits.tenant_capacity,
                    limits.worker_limit,
                );
                return Ok(Self::Local(LocalOrchestrator::start(
                    supervisor,
                    HashMap::from([(name, profile)]),
                    policy,
                )?));
            },
            RuntimeMode::RayManaged => "managed",
            RuntimeMode::Distributed => "distributed",
        };
        let mut command = profile.command();
        command.args(["--mode", ray_mode]);

        Ok(Self::Ray(RayOrchestrator::spawn(command, limits)?))
    }

    async fn shutdown(&mut self) -> RunResult {
        match self {
            Self::Native => Ok(()),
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
            Self::Native => Err(RuntimeDispatchError::Unavailable),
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
                .map_err(|error| match error {
                    RayError::QueueFull |
                    RayError::Admission(
                        LifecycleError::GlobalBudget |
                        LifecycleError::TenantBudget |
                        LifecycleError::WorkerLimit,
                    ) => RuntimeDispatchError::Backpressure,
                    other if other.cessation_confirmed() => {
                        RuntimeDispatchError::Unavailable
                    },
                    _ => RuntimeDispatchError::CessationUnconfirmed,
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
