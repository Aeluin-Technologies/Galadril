//! Vision command worker for operator-selected immutable inference
//! publications.
#![forbid(unsafe_code)]

mod worker_config;

use std::collections::{BTreeSet, HashMap, HashSet};
use std::env;
use std::error::Error;
use std::num::NonZeroUsize;
use std::path::PathBuf;
use std::time::Duration;

use chrono::TimeDelta;
use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
use galadril_vision::admission::PipelineCommand;
use galadril_vision::clock::SystemClock;
use galadril_vision::command_dispatch::{
    PartitionDelivery as _, dispatch_commands,
};
use galadril_vision::gateway::GatewayGolClient;
use galadril_vision::gol::{BrokerDeliveryError as _, GolPublicationGate};
use galadril_vision::ingress_kafka::{IngressKafka, TrustedSchemas};
use galadril_vision::kafka::{
    BrokerError, BrokerTarget, CommandDelivery, KafkaPublisher, VisionKafka,
};
use galadril_vision::ledger::LeaseDuration;
use galadril_vision::ledger_postgres::PostgresExecutionLedger;
use galadril_vision::ports::{ArtifactVerifier, Clock};
use galadril_vision::publication::{
    Publication, PublicationCatalog, PublicationId, ResourceClass,
    RoutingStrategy, StepKind,
};
use galadril_vision::publication_registry::RegistryPublications;
use galadril_vision::publication_repository::PublicationRepository;
use galadril_vision::runtime_journal::PgRayJournal;
use galadril_vision::schedule::CausalScheduler;
use galadril_vision::schedule_proofs::ScheduledProofFile;
use galadril_vision::worker_service::{
    BrokerFailure, CommandPublisher, NativeBinding, RuntimeDispatchError,
    ScientificBinding, ScientificRuntime, WorkerBinding, WorkerDestination,
    WorkerPublication, WorkerService, WorkerServiceError,
};
use secrecy::{ExposeSecret as _, SecretString};
use tokio::signal::unix::{SignalKind, signal};
use tracing::Instrument as _;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;
use vision_orchestration::model::ProfileId;
use vision_orchestration::pool::{LocalOrchestrator, LocalProfile};
use vision_orchestration::ray::{DriverExit, RayError, RayOrchestrator};
use vision_orchestration::runtime::{
    WorkerInvocation, WorkerReply, WorkerRuntime,
};
use vision_orchestration::supervisor::{LifecycleError, Supervisor};
use vision_orchestration::wire::RuntimeName;

use crate::worker_config::{
    CommandConcurrency, ConfigurationError, ISOLATED_PLUGIN_LAUNCHER,
    IngressConfig, PluginArtifactConfig, PublicationConfig,
    RAY_JOURNAL_DATABASE_ENV, ResolutionMode, RuntimeBackend, RuntimeConfig,
    VisionConfig, WorkerConfig,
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
        VisionConfig::Ingress(settings) => run_ingress(*settings).await,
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
        .map(SecretString::from)
        .map_err(|_| ConfigurationError::DatabaseCredential)?;
    let tenants = settings
        .publications
        .iter()
        .map(|config| {
            config.identity().map(|identity| identity.tenant().clone())
        })
        .collect::<Result<BTreeSet<_>, _>>()?
        .into_iter()
        .collect::<Vec<_>>();
    if tenants.is_empty() {
        return Err(ConfigurationError::Binding.into());
    }

    let registry = RegistryPublications::new(
        galadril_registry::grpc::registry_client(&settings.registry_endpoint)?,
    );
    let catalogue = registry.snapshot(Some(&tenants)).await?;
    let bindings =
        Bindings::new(&catalogue, settings.lane, settings.publications)?;
    let profiles = bindings.scientific_profiles()?;
    let plugin_profiles = bindings.plugin_profiles()?;
    if !profiles.is_empty() && !plugin_profiles.is_empty() {
        return Err(ConfigurationError::PluginIsolation.into());
    }
    let lane = settings.lane;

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
        database_url.expose_secret(),
        settings.database_connections,
        lease,
    )
    .await?;
    drop(database_url);
    if bindings.requires_identity_schema() {
        ledger.verify_identity_ownership_schema().await?;
    }
    let broker = VisionKafka::connect(
        &settings.brokers,
        &settings.consumer_group,
        lane,
    )?;
    let publisher =
        WorkerPublisher(KafkaPublisher::connect(&settings.brokers)?);
    let runtime = if !plugin_profiles.is_empty() {
        Runtime::start_plugin(
            settings
                .runtime
                .ok_or(ConfigurationError::PluginIsolation)?,
            plugin_profiles,
        )?
    } else if profiles.is_empty() {
        Runtime::Native
    } else {
        Runtime::start(
            settings.runtime.ok_or(ConfigurationError::Runtime)?,
            profiles,
        )
        .await?
    };
    let service = WorkerService::with_clock(
        ledger,
        runtime,
        publisher,
        gate,
        lease,
        renew,
        SystemClock,
    )?;
    let concurrency = settings
        .command_concurrency
        .map_or(NonZeroUsize::MIN, CommandConcurrency::get);
    let result =
        consume(&broker, &service, &catalogue, lane, &bindings, concurrency)
            .await;
    let stop = service.into_runtime().shutdown().await;
    if stop.is_err() {
        tracing::error!(event.name = "vision.runtime.shutdown.unconfirmed");
    }
    result.and(stop)
}

async fn consume(
    broker: &VisionKafka,
    service: &WorkerService<
        PostgresExecutionLedger,
        impl ScientificRuntime,
        WorkerPublisher,
        GatewayGolClient,
        SystemClock,
    >,
    catalogue: &PublicationCatalog,
    lane: ResourceClass,
    bindings: &Bindings,
    concurrency: NonZeroUsize,
) -> RunResult {
    let mut terminate = signal(SignalKind::terminate())?;
    let shutdown = async {
        tokio::select! {
            _ = terminate.recv() => Ok(()),
            result = tokio::signal::ctrl_c() => result.map_err(Into::into),
        }
    };
    tracing::info!(
        event.name = "service.ready",
        "Vision command worker ready"
    );
    let assignment_epoch = || broker.assignment_epoch();

    dispatch_commands(
        concurrency,
        async || broker.receive().await.map_err(Into::into),
        assignment_epoch,
        async |delivery| {
            handle_delivery(
                delivery,
                service,
                catalogue,
                lane,
                bindings,
                assignment_epoch,
            )
            .await
        },
        |delivery| broker.acknowledge(delivery).map_err(Into::into),
        shutdown,
    )
    .await
}

async fn handle_delivery(
    delivery: &CommandDelivery<'_>,
    service: &WorkerService<
        PostgresExecutionLedger,
        impl ScientificRuntime,
        WorkerPublisher,
        GatewayGolClient,
        SystemClock,
    >,
    catalogue: &PublicationCatalog,
    lane: ResourceClass,
    bindings: &Bindings,
    assignment_epoch: impl Fn() -> u64,
) -> RunResult {
    let mut command = match delivery.decode() {
        Ok(command) => command,
        Err(BrokerError::Payload(_) | BrokerError::Oversize) => {
            tracing::warn!(event.name = "vision.command.invalid");
            return Ok(());
        },
        Err(error) => return Err(error.into()),
    };
    let Some(binding) = bindings.get(&command) else {
        return Ok(());
    };
    if command.resource_class() != lane {
        tracing::warn!(event.name = "vision.command.lane.rejected");
        return Ok(());
    }

    let span = tracing::info_span!("vision.command.consume");
    if span.set_parent(delivery.trace_context()).is_err() {
        tracing::debug!(event.name = "vision.trace.parent.unavailable");
    }
    let mut waits = [250, 500, 1_000, 2_000, 4_000, 8_000].into_iter();
    loop {
        match service
            .handle(catalogue, lane, command, binding)
            .instrument(span.clone())
            .await
        {
            Ok(_) => return Ok(()),
            Err(error) if error.allows_local_redelivery() => {
                let Some(delay) = waits.next() else {
                    return Err(error.into());
                };
                if !matches!(error, WorkerServiceError::Backpressure) {
                    tracing::warn!(
                        event.name = "vision.command.gol.redelivery",
                        delay_ms = delay,
                    );
                }
                tokio::time::sleep(Duration::from_millis(delay)).await;
                if delivery.assignment_epoch() != assignment_epoch() {
                    return Ok(());
                }
                command = delivery.decode()?;
            },
            Err(error) => return Err(error.into()),
        }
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
                event.key.as_uuid(),
                event.correlation_id.as_uuid(),
                &event.payload,
            )
            .await
            .map_err(|error| {
                if error.is_confirmed_rejection() {
                    BrokerFailure::Rejected
                } else {
                    BrokerFailure::Unconfirmed
                }
            })
    }
}

struct Bindings(
    HashMap<PublicationId, HashMap<RuntimeName, ConfiguredBinding>>,
);

impl Bindings {
    fn new(
        catalogue: &PublicationCatalog,
        lane: ResourceClass,
        configs: Vec<PublicationConfig>,
    ) -> RunResult<Self> {
        let mut routes: HashMap<_, HashMap<_, _>> = HashMap::new();
        for config in configs {
            let identity = config.identity()?;
            let publication = catalogue
                .get(&identity)
                .ok_or(ConfigurationError::Publication)?;
            let step = config.step.clone();
            let (binding, route_lane) = binding(publication, config)?;
            if route_lane != lane ||
                routes
                    .entry(identity)
                    .or_default()
                    .insert(step, binding)
                    .is_some()
            {
                return Err(ConfigurationError::Binding.into());
            }
        }

        Ok(Self(routes))
    }

    fn get(&self, command: &PipelineCommand) -> Option<WorkerBinding<'_>> {
        self.0
            .get(command.identity())?
            .get(command.step_id())
            .map(ConfiguredBinding::as_ref)
    }

    fn requires_identity_schema(&self) -> bool {
        self.0.values().flat_map(HashMap::values).any(|binding| {
            matches!(
                binding,
                ConfiguredBinding::Scientific { identity: true, .. }
            )
        })
    }

    fn scientific_profiles(
        &self,
    ) -> Result<HashSet<RuntimeName>, ConfigurationError> {
        let mut profiles = HashSet::new();
        for binding in self.0.values().flat_map(HashMap::values) {
            if let ConfiguredBinding::Scientific { profile, .. } = binding &&
                !profiles.insert(profile.clone())
            {
                return Err(ConfigurationError::DuplicateProfile);
            }
        }
        Ok(profiles)
    }

    fn plugin_profiles(
        &self,
    ) -> Result<HashMap<RuntimeName, &PluginLaunch>, ConfigurationError> {
        let mut profiles = HashMap::new();
        for binding in self.0.values().flat_map(HashMap::values) {
            if let ConfiguredBinding::Plugin {
                profile, launch, ..
            } = binding &&
                profiles.insert(profile.clone(), launch).is_some()
            {
                return Err(ConfigurationError::DuplicateProfile);
            }
        }
        Ok(profiles)
    }
}

enum ConfiguredBinding {
    Native(NativeBinding),
    Plugin {
        profile: RuntimeName,
        binding: ScientificBinding,
        launch: PluginLaunch,
    },
    Scientific {
        profile: RuntimeName,
        binding: ScientificBinding,
        identity: bool,
    },
}

impl ConfiguredBinding {
    const fn as_ref(&self) -> WorkerBinding<'_> {
        match self {
            Self::Native(binding) => WorkerBinding::Native(binding),
            Self::Scientific { binding, .. } |
            Self::Plugin { binding, .. } => WorkerBinding::Scientific(binding),
        }
    }
}

struct PluginLaunch {
    artifact: PluginArtifactConfig,
    step: RuntimeName,
    capability_id: String,
    capability_version: String,
    publication_sha256: String,
}

impl PluginLaunch {
    fn local_profile(&self, profile: &RuntimeName) -> RunResult<LocalProfile> {
        let digest = self.artifact.artifact_sha256.as_str();
        Ok(LocalProfile::new(
            PathBuf::from(ISOLATED_PLUGIN_LAUNCHER),
            vec![
                "--layout".into(),
                self.artifact.oci_layout.clone().into_os_string(),
                "--artifact-sha256".into(),
                digest.into(),
                "--parent-pid".into(),
                std::process::id().to_string().into(),
                "--".into(),
                "--profile".into(),
                profile.as_str().into(),
                "--entrypoint".into(),
                self.step.as_str().into(),
                "--capability-id".into(),
                self.capability_id.as_str().into(),
                "--capability-version".into(),
                self.capability_version.as_str().into(),
                "--publication-sha256".into(),
                self.publication_sha256.as_str().into(),
                "--artifact-sha256".into(),
                digest.into(),
            ],
            Default::default(),
        )?)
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
    if config.resolution_mode.is_some() && kind != StepKind::Resolve {
        return Err(ConfigurationError::Publication.into());
    }
    if (kind == StepKind::Algorithm) != config.plugin_artifact.is_some() {
        return Err(ConfigurationError::PluginIsolation.into());
    }
    if let Some(artifact) = config.plugin_artifact {
        if !artifact.oci_layout.is_absolute() {
            return Err(ConfigurationError::PluginIsolation.into());
        }
        let profile = config.profile.ok_or(ConfigurationError::Runtime)?;
        let resources = config.resources.ok_or(ConfigurationError::Runtime)?;
        let binding = ScientificBinding::plugin_algorithm(
            publication,
            config.step.clone(),
            profile.clone(),
            resources,
            artifact.artifact_sha256.as_str(),
        )?;
        let launch = PluginLaunch {
            artifact,
            step: config.step,
            capability_id: step
                .capability_id()
                .ok_or(ConfigurationError::PluginIsolation)?
                .to_owned(),
            capability_version: step
                .capability_version()
                .ok_or(ConfigurationError::PluginIsolation)?
                .to_owned(),
            publication_sha256: publication.definition_sha256().to_owned(),
        };
        return Ok((
            ConfiguredBinding::Plugin {
                profile,
                binding,
                launch,
            },
            lane,
        ));
    }
    if matches!(kind, StepKind::Forward | StepKind::Filter) ||
        (kind == StepKind::Route &&
            step.routing() == Some(RoutingStrategy::Metadata))
    {
        let binding =
            NativeBinding::compile(publication, config.step.as_str())?;
        return Ok((ConfiguredBinding::Native(binding), lane));
    }

    let profile = config.profile.ok_or(ConfigurationError::Runtime)?;
    let resources = config.resources.ok_or(ConfigurationError::Runtime)?;
    let identity = publication.identity();
    let identity_enabled = matches!(
        config.resolution_mode.unwrap_or_default(),
        ResolutionMode::Identity
    ) && kind == StepKind::Resolve;
    let binding = match kind {
        StepKind::Inference if step.inference_affinity().is_some() => {
            ScientificBinding::new(
                identity.clone(),
                config.step,
                profile.clone(),
                resources,
            )
        },
        StepKind::Resolve
            if step.capability_id().is_none() && identity_enabled =>
        {
            ScientificBinding::identity_resolution(
                identity.clone(),
                config.step,
                profile.clone(),
                resources,
            )
        },
        StepKind::Resolve if step.capability_id().is_none() => {
            ScientificBinding::read_only_resolution(
                identity.clone(),
                config.step,
                profile.clone(),
                resources,
            )
        },
        StepKind::Sink if step.capability_id().is_none() => {
            ScientificBinding::transactional_sink(
                identity.clone(),
                config.step,
                profile.clone(),
                resources,
            )
        },
        StepKind::Sink => ScientificBinding::hipporag2_sink(
            publication,
            config.step,
            profile.clone(),
            resources,
        )?,
        StepKind::Route if step.routing() == Some(RoutingStrategy::Regex) => {
            ScientificBinding::regex_route(
                publication,
                config.step,
                profile.clone(),
                resources,
            )?
        },
        StepKind::Route if step.routing() == Some(RoutingStrategy::Slm) => {
            ScientificBinding::slm_route(
                publication,
                config.step,
                profile.clone(),
                resources,
            )?
        },
        StepKind::Causal if step.capability_id().is_none() => {
            ScientificBinding::causal(
                identity.clone(),
                config.step,
                profile.clone(),
                resources,
            )
        },
        _ => return Err(ConfigurationError::Publication.into()),
    };

    Ok((
        ConfiguredBinding::Scientific {
            profile,
            binding,
            identity: identity_enabled,
        },
        lane,
    ))
}

struct PinnedArtifactApprovals(
    HashMap<RuntimeName, galadril_vision::ArtifactDigest>,
);

impl ArtifactVerifier for PinnedArtifactApprovals {
    fn approves(
        &self,
        profile: &ProfileId,
        digest: &galadril_vision::ArtifactDigest,
    ) -> bool {
        self.0.get(profile.as_str()) == Some(digest)
    }
}

enum Runtime {
    Native,
    Local {
        runtime: LocalOrchestrator,
        plugin_artifacts: Option<PinnedArtifactApprovals>,
    },
    Ray(RayOrchestrator),
}

impl Runtime {
    async fn start(
        settings: RuntimeConfig,
        names: HashSet<RuntimeName>,
    ) -> RunResult<Self> {
        let (backend, profile, policy, limits) = settings.profile()?;
        match backend {
            RuntimeBackend::Local => {
                let supervisor = Supervisor::new(
                    limits.capacity,
                    limits.tenant_capacity,
                    limits.worker_limit,
                );
                Ok(Self::Local {
                    runtime: LocalOrchestrator::start(
                        supervisor,
                        names
                            .into_iter()
                            .map(|name| (name, profile.clone()))
                            .collect(),
                        policy,
                    )?,
                    plugin_artifacts: None,
                })
            },
            RuntimeBackend::Ray { mode, scope } => {
                let mut command = profile.command();
                command.args(["--mode", mode]);

                let database_url = env::var(RAY_JOURNAL_DATABASE_ENV)
                    .map(SecretString::from)
                    .map_err(|_| ConfigurationError::JournalCredential)?;
                let journal =
                    PgRayJournal::connect(database_url.expose_secret(), scope)
                        .await?;
                drop(database_url);
                let runtime = RayOrchestrator::spawn_recoverable(
                    command,
                    limits,
                    Box::new(journal),
                )
                .await?;
                Ok(Self::Ray(runtime))
            },
        }
    }

    fn start_plugin(
        settings: RuntimeConfig,
        launches: HashMap<RuntimeName, &PluginLaunch>,
    ) -> RunResult<Self> {
        settings.check_isolated_plugin_launcher()?;
        if !cfg!(target_os = "linux") ||
            !std::path::Path::new(ISOLATED_PLUGIN_LAUNCHER).is_file()
        {
            return Err(ConfigurationError::PluginIsolation.into());
        }
        let (_, _, policy, limits) = settings.profile()?;
        let mut profiles = HashMap::with_capacity(launches.len());
        let mut artifacts = HashMap::with_capacity(launches.len());
        for (profile, launch) in launches {
            profiles.insert(profile.clone(), launch.local_profile(&profile)?);
            artifacts.insert(profile, launch.artifact.artifact_sha256.clone());
        }

        let supervisor = Supervisor::new(
            limits.capacity,
            limits.tenant_capacity,
            limits.worker_limit,
        );
        Ok(Self::Local {
            runtime: LocalOrchestrator::start(supervisor, profiles, policy)?,
            plugin_artifacts: Some(PinnedArtifactApprovals(artifacts)),
        })
    }

    async fn shutdown(&mut self) -> RunResult {
        match self {
            Self::Native => Ok(()),
            Self::Local { runtime, .. } => Ok(runtime.shutdown().await?),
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
        invocation: WorkerInvocation,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        match self {
            Self::Native => Err(RuntimeDispatchError::Unavailable),
            Self::Local {
                runtime,
                plugin_artifacts: None,
            } => ScientificRuntime::execute(runtime, invocation).await,
            Self::Local { .. } => Err(RuntimeDispatchError::Unavailable),
            Self::Ray(runtime) => WorkerRuntime::execute(runtime, invocation)
                .await
                .map_err(|error| match error {
                    RayError::QueueFull |
                    RayError::Admission(
                        LifecycleError::GlobalBudget |
                        LifecycleError::TenantBudget |
                        LifecycleError::WorkerLimit,
                    ) => RuntimeDispatchError::Backpressure,
                    RayError::DeadlineSettled => {
                        RuntimeDispatchError::DeadlineExceeded
                    },
                    other if other.cessation_confirmed() => {
                        RuntimeDispatchError::Unavailable
                    },
                    _ => RuntimeDispatchError::CessationUnconfirmed,
                }),
        }
    }

    async fn execute_plugin(
        &self,
        invocation: WorkerInvocation,
        approved_artifact_sha256: &galadril_vision::ArtifactDigest,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        let Self::Local {
            runtime,
            plugin_artifacts: Some(artifacts),
        } = self
        else {
            return Err(RuntimeDispatchError::Unavailable);
        };
        if !artifacts
            .approves(invocation.affinity.profile(), approved_artifact_sha256)
        {
            return Err(RuntimeDispatchError::Unavailable);
        }
        ScientificRuntime::execute(runtime, invocation).await
    }
}

async fn run_ingress(settings: IngressConfig) -> RunResult {
    let clock = SystemClock;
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
    let mut gateway = GatewayGolClient::new(
        &settings.gateway_origin,
        settings.gateway_key_file,
    )?;
    if settings.attest_native_inputs {
        gateway = gateway.with_ingress_handoff_issuer()?;
    }
    let gate = GolPublicationGate::new(gateway);
    let publisher = KafkaPublisher::connect(&settings.brokers)?;
    let mut publications =
        registry.snapshot(settings.tenants.as_deref()).await?;
    let mut subscribed = source.subscribe(&publications)?;
    let mut schedule = if let Some(config) = settings.causal_schedule {
        let proof_limit = NonZeroUsize::new(1_048_576)
            .ok_or(ConfigurationError::Document)?;
        let proofs = ScheduledProofFile::load(
            &config.proofs_path,
            &config.raw_bucket,
            proof_limit,
        )?;
        let replay_age =
            TimeDelta::seconds(i64::from(config.replay_seconds.get()));
        let scheduler =
            CausalScheduler::new(&publications, config.after, replay_age)?;
        Some((scheduler, proofs))
    } else {
        None
    };
    let mut schedule_tick = tokio::time::interval(Duration::from_secs(1));
    schedule_tick
        .set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);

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
                        if let Some((scheduler, _)) = &mut schedule &&
                            scheduler.refresh(&publications, clock.now()).is_err()
                        {
                            tracing::warn!(event.name = "vision.causal_schedule.refresh.rejected");
                        }
                    }
                    Err(_) => tracing::warn!(event.name = "vision.publication.discovery.unavailable"),
                }
            }
            _ = schedule_tick.tick(), if schedule.is_some() => {
                if let Some((scheduler, proofs)) = &mut schedule {
                    let now = clock.now();
                    if scheduler.next_wake().is_some_and(|due| due <= now) &&
                        scheduler.dispatch_one(now, &publications, proofs, &gate, &publisher).await.is_err()
                    {
                        tracing::warn!(event.name = "vision.causal_schedule.dispatch.unconfirmed");
                    }
                }
            }
            delivery = source.receive(), if subscribed => {
                let delivery = delivery?;
                if let Ok(identity) = delivery.publication_identity()
                    && publications.get(&identity).is_none()
                {
                    publications = registry.snapshot(settings.tenants.as_deref()).await?;
                }
                source.dispatch(delivery, &publications, &gate, &publisher).await?;
            }
        }
    }
}
