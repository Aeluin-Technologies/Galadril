"""FastStream application factory for local or shared Ray-backed workers."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from enum import StrEnum
from importlib import import_module
from typing import Protocol, cast

from faststream import FastStream
from faststream.confluent import KafkaBroker, KafkaMessage
from faststream.confluent.helpers.config import ConfluentConfig
from faststream.confluent.opentelemetry import KafkaTelemetryMiddleware
from faststream.middlewares import AckPolicy
from galadril_ontology import GatewayGolClient, GolRuntimeManager
from galadril_pipeline.events import PipelineCommand, ResourceClass
from opentelemetry import metrics as otel_metrics
from opentelemetry import trace
from structlog.stdlib import get_logger

from galadril_vision.actors.dispatcher import ActorHandle, RayActorDispatcher
from galadril_vision.common.config import VisionConfig
from galadril_vision.common.pipelines import (
    PipelineRuntimeRegistry,
    PipelineUnavailable,
)
from galadril_vision.common.schemas import CanonicalRecord
from galadril_vision.connectors.authz.outbox import AuthzOutboxFlusher
from galadril_vision.connectors.kafka.producer import KafkaJsonProducer
from galadril_vision.connectors.kafka.schemas import EventNormalizer
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.pipeline.ledger import PostgresExecutionLedger
from galadril_vision.streaming.codec import AvroMessageDecoder
from galadril_vision.streaming.handlers import (
    AvroEnvelope,
    CommandHandler,
    CommandInProgress,
    IngressHandler,
    Publisher,
)
from galadril_vision.streaming.security import GatewayPublicationGate
from galadril_vision.streaming.timer import (
    CronCommandPublisher,
    ScheduledCommandFactory,
)
from galadril_vision.streaming.topics import TopicLayout
from galadril_vision.telemetry.metrics import PipelineMetrics

logger = get_logger(__name__)
faststream_logger = logging.getLogger("galadril_vision.faststream")
_LOCAL_RAY_AGENT_REGISTER_TIMEOUT_MS = 120_000
_BACKGROUND_START_TIMEOUT_SECONDS = 30.0
_BACKGROUND_DRAIN_TIMEOUT_SECONDS = 10.0


class ServiceRole(StrEnum):
    """Deployment roles that scale independently on one shared code artifact."""

    ALL = "all"
    INGRESS = "ingress"
    CPU = "cpu"
    GPU = "gpu"
    CAUSAL = "causal"


class _RayTask(Protocol):
    """Bound Ray task used by the runtime readiness probe."""

    def remote(self) -> object:
        """Schedules the bound function on a Ray worker."""


class _RayRuntime(Protocol):
    """Driver operations used to acquire and release the local Ray lifecycle."""

    def init(
        self,
        *,
        address: str | None,
        namespace: str,
        ignore_reinit_error: bool,
        log_to_driver: bool,
        num_cpus: int | None = None,
        num_gpus: int | None = None,
        include_dashboard: bool | None = None,
        _system_config: dict[str, int] | None = None,
        _metrics_export_port: int | None = None,
    ) -> object: ...

    def is_initialized(self) -> bool: ...

    def shutdown(self) -> None: ...

    def remote(self, function: Callable[[], bool]) -> _RayTask:
        """Binds one function for remote execution."""
        ...

    def get(self, reference: object) -> object:
        """Reads one driver-owned probe object."""


class _Runtime:
    """Owns mutable process resources while handlers remain statically registered."""

    __slots__ = (
        "command_handler",
        "config",
        "authz_stop",
        "authz_task",
        "metrics",
        "postgres",
        "ray_started",
        "resources",
        "registry",
        "topics",
    )

    def __init__(
        self,
        *,
        config: VisionConfig,
        resources: tuple[ResourceClass, ...],
        registry: PipelineRuntimeRegistry,
        topics: TopicLayout,
        metrics: PipelineMetrics,
    ) -> None:
        self.config = config
        self.authz_stop = asyncio.Event()
        self.authz_task: asyncio.Task[None] | None = None
        self.resources = resources
        self.registry = registry
        self.topics = topics
        self.metrics = metrics
        self.postgres: PostgresClient | None = None
        self.ray_started = False
        self.command_handler: dict[str, CommandHandler] | None = None

    async def start(self, publisher: Publisher) -> None:
        """Initializes process-owned runtimes before accepting broker traffic."""
        if not self.resources:
            return
        self.postgres = PostgresClient(self.config.postgres)
        await self.postgres.connect(initialize_database_infrastructure=True)
        self.ray_started = _initialize_ray(self.config)
        actor_pools = {
            resource: _create_actor_pool(
                self.config, self.registry.configs, resource
            )
            for resource in self.resources
        }
        dispatcher = RayActorDispatcher(actor_pools, self.metrics)
        ledger = PostgresExecutionLedger(self.postgres)
        self.command_handler = {
            config.name: CommandHandler(
                routes=self.registry.routes_for(config.name),
                publisher=publisher,
                dispatcher=dispatcher,
                ledger=ledger,
                topics=self.topics,
                metrics=self.metrics,
                publication_gate=_publication_gate(config),
            )
            for config in self.registry.configs
        }

    async def start_background(self, publisher: Publisher) -> None:
        """Starts the CPU outbox after Kafka connects and waits for database readiness.

        Args:
            publisher: Connected publisher used for dead-letter records.

        Raises:
            TimeoutError: If the outbox cannot open its maintenance connection
                before the startup deadline.
            asyncio.CancelledError: If startup is cancelled. The owned worker
                is cancelled and joined before the exception propagates.
            Exception: If opening the maintenance connection fails. The worker
                is joined and the original startup exception propagates.
        """
        if ResourceClass.CPU not in self.resources or self.postgres is None:
            return
        normalization = (
            "tenant"
            if os.getenv("APP_ENV", "production") == "development"
            else None
        )
        flusher = AuthzOutboxFlusher(
            spicedb_cfg=self.config.spicedb,
            kafka_cfg=self.config.kafka,
            dlq_producer=KafkaJsonProducer(publisher),
            subject_normalization_type=normalization,
        )
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        async def run_outbox() -> None:
            if self.postgres is None:
                ready.set_exception(
                    RuntimeError("PostgreSQL runtime is unavailable")
                )
                return
            try:
                async with self.postgres.maintenance_connection() as connection:
                    ready.set_result(None)
                    await flusher.run_forever(
                        conn=connection,
                        stop_event=self.authz_stop,
                    )
            except asyncio.CancelledError:
                if not ready.done():
                    ready.cancel()
                raise
            except Exception as error:
                if not ready.done():
                    ready.set_exception(error)
                logger.error(
                    "authz_outbox_worker_stopped",
                    error_type=type(error).__name__,
                )
                raise

        self.authz_task = asyncio.create_task(
            run_outbox(), name="authz-outbox-flusher"
        )
        try:
            await asyncio.wait_for(
                asyncio.shield(ready),
                timeout=_BACKGROUND_START_TIMEOUT_SECONDS,
            )
        except (Exception, asyncio.CancelledError):
            # No startup waiter remains to consume a secondary readiness error.
            ready.cancel()
            self.authz_task.cancel()
            try:
                await asyncio.gather(self.authz_task, return_exceptions=True)
            finally:
                self.authz_task = None
            raise
        logger.info("authz_outbox_worker_started")

    async def stop_background(self) -> None:
        """Requests cooperative outbox shutdown and joins its task.

        The normal shutdown hook runs while Kafka can still publish. Exceeding
        the drain deadline cancels the worker and waits for its cleanup.

        Raises:
            asyncio.CancelledError: If the caller cancels shutdown.
            Exception: If the outbox worker fails during shutdown.
        """
        self.authz_stop.set()
        if self.authz_task is None:
            return
        try:
            await asyncio.wait_for(
                self.authz_task, timeout=_BACKGROUND_DRAIN_TIMEOUT_SECONDS
            )
        except TimeoutError:
            self.authz_task.cancel()
            try:
                await self.authz_task
            except asyncio.CancelledError:
                logger.debug("authz_outbox_worker_cancelled")
        finally:
            self.authz_task = None

    async def close(self) -> None:
        """Stops owned Ray work and attempts PostgreSQL release on every exit.

        Raises:
            Exception: If either resource fails to close.
        """
        try:
            if self.ray_started:
                await asyncio.to_thread(_shutdown_ray)
                self.ray_started = False
        finally:
            if self.postgres is not None:
                await self.postgres.close()
                self.postgres = None


class _CronPublishers:
    """Owns scheduled publisher tasks within one FastStream lifespan."""

    __slots__ = ("_publishers", "_stop", "_tasks")

    def __init__(self, publishers: tuple[CronCommandPublisher, ...]) -> None:
        self._publishers = publishers
        self._stop = asyncio.Event()
        self._tasks: tuple[asyncio.Task[None], ...] = ()

    async def start(self) -> None:
        """Starts each publisher after the broker accepts traffic."""
        if self._tasks:
            return
        self._stop.clear()
        self._tasks = tuple(
            asyncio.create_task(
                publisher.run(self._stop),
                name=f"pipeline-cron-publisher-{index}",
            )
            for index, publisher in enumerate(self._publishers)
        )

    async def stop(self) -> tuple[Exception, ...]:
        """Joins publishers and returns failures for reporting after shutdown.

        A publisher still active at the drain deadline is cancelled and joined.

        Raises:
            asyncio.CancelledError: If the shutdown caller is cancelled,
                after cancelling and joining the workers.
        """
        if not self._tasks:
            return ()

        self._stop.set()
        completed = asyncio.gather(*self._tasks, return_exceptions=True)
        try:
            try:
                await asyncio.wait_for(
                    asyncio.shield(completed),
                    timeout=_BACKGROUND_DRAIN_TIMEOUT_SECONDS,
                )
            except (TimeoutError, asyncio.CancelledError) as error:
                for task in self._tasks:
                    task.cancel()
                if isinstance(error, asyncio.CancelledError):
                    await completed
                    raise
                logger.warning("cron_publisher_drain_timed_out")

            failures = tuple(
                result
                for result in await completed
                if isinstance(result, Exception)
            )
        finally:
            self._tasks = ()

        for failure in failures:
            logger.error(
                "cron_publisher_stopped", error_type=type(failure).__name__
            )
        return failures


class _MultiPipelineIngress:
    """Routes one normalized record into its immutable published DAG."""

    __slots__ = ("_handlers", "_registry")

    def __init__(
        self,
        registry: PipelineRuntimeRegistry,
        handlers: dict[str, IngressHandler],
    ) -> None:
        self._registry = registry
        self._handlers = handlers

    async def handle(
        self, envelope: AvroEnvelope
    ) -> tuple[PipelineCommand, ...]:
        started_at = time.perf_counter()
        fallback = next(iter(self._handlers.values()))
        try:
            normalized = EventNormalizer.normalize(
                envelope.payload, envelope.source_id
            )
            record = CanonicalRecord.model_validate(normalized)
        except Exception as error:
            return await fallback.reject(envelope, error, started_at=started_at)
        if record.tenant_id != envelope.tenant_id:
            return await fallback.reject(
                envelope,
                PipelineUnavailable(
                    "Payload tenant does not match its trusted Kafka identity"
                ),
                started_at=started_at,
            )
        source_id = record.source
        try:
            config = self._registry.for_ingress_identity(
                envelope.tenant_id,
                envelope.pipeline_id,
                envelope.revision_id,
                source_id,
            )
        except PipelineUnavailable:
            if source_id == envelope.source_id:
                return await fallback.reject(
                    envelope,
                    PipelineUnavailable(
                        "No published pipeline accepts this immutable source identity"
                    ),
                    started_at=started_at,
                )
            source_id = envelope.source_id
            try:
                config = self._registry.for_ingress_identity(
                    envelope.tenant_id,
                    envelope.pipeline_id,
                    envelope.revision_id,
                    source_id,
                )
            except PipelineUnavailable as error:
                return await fallback.reject(
                    envelope, error, started_at=started_at
                )
        if config.runtime_tenant_id != record.tenant_id:
            return await fallback.reject(
                envelope,
                PipelineUnavailable(
                    "Published pipeline tenant does not match normalized record"
                ),
                started_at=started_at,
            )
        return await self._handlers[config.name].handle_record(
            envelope,
            record,
            started_at=started_at,
            source_id=source_id,
        )


def build_stream_app(
    config: VisionConfig,
    *,
    role: ServiceRole = ServiceRole.ALL,
    topics: TopicLayout | None = None,
    pipelines: Sequence[VisionConfig] | None = None,
) -> FastStream:
    """Builds an instrumented FastStream app with an owned broker lifecycle.

    Args:
        config: Trusted connector settings and default pipeline configuration.
        role: Deployment role that selects ingress or command consumers.
        topics: Optional override for the durable pipeline topic layout.
        pipelines: Published configurations served by this process.

    Returns:
        A FastStream app whose CPU outbox and cron publishers start after
        Kafka connects and drain before Kafka disconnects. An outbox startup
        failure attempts broker shutdown and propagates the original failure.
        When FastStream skips its normal shutdown hooks, the lifespan drains
        background publishers, closes Kafka, then releases the decoder and
        runtime.
    """
    topic_layout = topics or TopicLayout()
    registry = PipelineRuntimeRegistry(pipelines or (config,))
    pipeline_metrics = PipelineMetrics()
    resources = _resources_for_role(role)
    runtime = _Runtime(
        config=config,
        resources=resources,
        registry=registry,
        topics=topic_layout,
        metrics=pipeline_metrics,
    )
    confluent_config: ConfluentConfig = {"enable.auto.commit": False}
    broker = KafkaBroker(
        config.kafka.brokers,
        config=confluent_config,
        acks="all",
        enable_idempotence=True,
        middlewares=(
            KafkaTelemetryMiddleware(
                tracer_provider=trace.get_tracer_provider(),
                meter_provider=otel_metrics.get_meter_provider(),
                include_messages_counters=True,
            ),
        ),
        logger=faststream_logger,
    )
    # FastStream accepts JSON values but declares an invariant recursive dict.
    publisher = cast(Publisher, cast(object, broker))
    ingress_handler = _MultiPipelineIngress(
        registry,
        {
            pipeline.name: IngressHandler(
                pipeline=pipeline.name,
                tenant_id=pipeline.runtime_tenant_id,
                routes=registry.routes_for(pipeline.name),
                publisher=publisher,
                topics=topic_layout,
                metrics=pipeline_metrics,
                publication_gate=_publication_gate(pipeline),
            )
            for pipeline in registry.configs
        },
    )

    decoder: AvroMessageDecoder | None = None
    if role in {ServiceRole.ALL, ServiceRole.INGRESS}:
        decoder = AvroMessageDecoder(
            sources=list(registry.sources),
            schema_registry_url=config.kafka.schema_registry,
        )
        _register_ingress(
            broker,
            config,
            registry.topics,
            decoder,
            ingress_handler,
        )
    for resource in resources:
        _register_command_worker(broker, config, runtime, resource)

    shutdown_errors: list[Exception] = []
    broker_requires_stop = False
    timers = tuple(
        CronCommandPublisher(
            factory=ScheduledCommandFactory(
                pipeline.to_pipeline_config(),
                registry.routes_for(pipeline.name),
                tenant_id=pipeline.runtime_tenant_id,
            ),
            publisher=publisher,
            topics=topic_layout,
            publication_gate=_publication_gate(pipeline),
        )
        for pipeline in registry.configs
        if registry.routes_for(pipeline.name).scheduled_steps
    )
    cron_publishers = _CronPublishers(timers)

    async def stop_timers() -> None:
        shutdown_errors.extend(await cron_publishers.stop())

    async def stop_outbox() -> None:
        try:
            await runtime.stop_background()
        except Exception as error:
            shutdown_errors.append(error)

    async def mark_broker_start_requested() -> None:
        nonlocal broker_requires_stop
        # Kafka startup can fail after opening only some of its resources.
        broker_requires_stop = True

    async def mark_broker_stopped() -> None:
        nonlocal broker_requires_stop
        broker_requires_stop = False

    async def stop_owned_broker() -> None:
        nonlocal broker_requires_stop
        if not broker_requires_stop:
            return
        broker_requires_stop = False
        try:
            await broker.stop()
        except Exception as error:
            shutdown_errors.append(error)
            logger.warning(
                "streaming_broker_cleanup_failed",
                error_type=type(error).__name__,
            )

    @asynccontextmanager
    async def lifespan() -> AsyncGenerator[None]:
        shutdown_errors.clear()
        async with AsyncExitStack() as cleanup:
            # Exceptional exits may bypass the broker's shutdown hooks.
            cleanup.push_async_callback(runtime.close)
            if decoder is not None:
                cleanup.push_async_callback(decoder.close)
            cleanup.push_async_callback(stop_owned_broker)
            cleanup.push_async_callback(stop_outbox)
            cleanup.push_async_callback(stop_timers)

            await runtime.start(publisher)
            yield
        if len(shutdown_errors) == 1:
            raise shutdown_errors[0]
        if shutdown_errors:
            raise ExceptionGroup(
                "Streaming background shutdown failed", shutdown_errors
            )

    app = FastStream(
        broker,
        logger=faststream_logger,
        lifespan=lifespan,
        on_startup=(mark_broker_start_requested,),
        after_shutdown=(mark_broker_stopped,),
    )

    if ResourceClass.CPU in resources:

        @app.after_startup
        async def start_outbox() -> None:
            try:
                await runtime.start_background(publisher)
            except BaseException:
                # FastStream leaves the broker open when a startup hook fails.
                await stop_owned_broker()
                raise

        app.on_shutdown(stop_outbox)

    if role in {ServiceRole.ALL, ServiceRole.INGRESS} and timers:
        app.after_startup(cron_publishers.start)
        app.on_shutdown(stop_timers)

    return app


def _register_ingress(
    broker: KafkaBroker,
    config: VisionConfig,
    source_topics: tuple[str, ...],
    decoder: AvroMessageDecoder,
    handler: _MultiPipelineIngress,
) -> None:
    """Registers one-message Avro consumers so every Trace ID has one parent."""
    if not source_topics:
        raise ValueError(
            "At least one Kafka source topic is required for ingress"
        )

    @broker.subscriber(
        *source_topics,
        group_id=f"{config.kafka.group_id}-ingress",
        auto_offset_reset=config.kafka.auto_offset_reset,
        decoder=decoder,
        batch=False,
        ack_policy=AckPolicy.MANUAL,
        title="Avro source ingress",
    )
    async def consume_source(
        event: AvroEnvelope, message: KafkaMessage
    ) -> None:
        try:
            await handler.handle(event)
        except Exception:
            await message.nack()
            raise
        await message.ack()


def _register_command_worker(
    broker: KafkaBroker,
    config: VisionConfig,
    runtime: _Runtime,
    resource: ResourceClass,
) -> None:
    """Registers a bounded-concurrency worker for exactly one resource topic."""
    topic = runtime.topics.commands_for(resource)

    @broker.subscriber(
        topic,
        group_id=f"{config.kafka.group_id}-{resource.value}",
        auto_offset_reset=config.kafka.auto_offset_reset,
        batch=False,
        ack_policy=AckPolicy.MANUAL,
        title=f"{resource.value.upper()} Ray command worker",
    )
    async def consume_command(
        command: PipelineCommand, message: KafkaMessage
    ) -> None:
        handlers = runtime.command_handler
        if handlers is None:
            await message.nack()
            raise RuntimeError("Command worker runtime is not initialized")
        try:
            runtime.registry.for_command(command.tenant_id, command.pipeline)
            handler = handlers[command.pipeline]
        except (KeyError, PipelineUnavailable):
            await message.reject()
            raise ValueError(
                "Command does not match a loaded tenant pipeline revision"
            ) from None
        if command.resource_class is not resource:
            await message.reject()
            raise ValueError(
                f"Command resource '{command.resource_class}' does not match "
                f"topic resource '{resource}'"
            )
        try:
            await handler.handle(command)
        except CommandInProgress:
            await message.nack()
            return
        except Exception:
            await message.nack()
            raise
        await message.ack()


def _resources_for_role(role: ServiceRole) -> tuple[ResourceClass, ...]:
    """Maps deployment roles to the Ray pools required in that process."""
    if role is ServiceRole.ALL:
        return (ResourceClass.CPU, ResourceClass.GPU, ResourceClass.CAUSAL)
    if role is ServiceRole.CPU:
        return (ResourceClass.CPU,)
    if role is ServiceRole.GPU:
        return (ResourceClass.GPU,)
    if role is ServiceRole.CAUSAL:
        return (ResourceClass.CAUSAL,)
    return ()


def _inherit_ray_pythonpath() -> None:
    """Prefer bundled wheels without losing operator-configured model modules."""
    configured = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    os.environ["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys(path for path in (*sys.path, *configured) if path)
    )


def _load_ray_driver() -> _RayRuntime:
    """Load Ray lazily and use only the broker's driver contract."""
    # Ray's dynamic overloads do not describe the driver's narrow protocol.
    driver = cast(object, import_module("ray"))
    return cast(_RayRuntime, driver)


def _initialize_ray(config: VisionConfig) -> bool:
    """Acquire Ray on the broker process before accepting work.

    Args:
        config: Driver namespace and local or remote runtime settings.

    Returns:
        True if this process started a runtime and must shut it down.

    Raises:
        Exception: If startup or either driver readiness probe fails.
    """
    runtime = _load_ray_driver()
    if runtime.is_initialized():
        return False
    address = _resolve_ray_address(config)
    if address is None:
        _inherit_ray_pythonpath()
        metrics_port = os.getenv("RAY_METRICS_EXPORT_PORT")
        runtime.init(
            address=None,
            namespace=config.ray.namespace,
            ignore_reinit_error=True,
            log_to_driver=False,
            num_cpus=config.ray.num_cpus,
            num_gpus=config.ray.num_gpus,
            include_dashboard=False,
            # Large production images can exceed Ray's 30-second Linux
            # registration window while importing the agent dependencies.
            _system_config={
                "agent_register_timeout_ms": (
                    _LOCAL_RAY_AGENT_REGISTER_TIMEOUT_MS
                )
            },
            _metrics_export_port=int(metrics_port) if metrics_port else None,
        )
    else:
        runtime.init(
            address=address,
            namespace=config.ray.namespace,
            ignore_reinit_error=True,
            log_to_driver=False,
        )
    try:
        _verify_ray_runtime(runtime)
    except BaseException:
        # The caller only takes ownership after successful readiness probes.
        try:
            runtime.shutdown()
        except Exception as error:
            logger.warning(
                "ray_runtime_startup_cleanup_failed",
                error_type=type(error).__name__,
            )
        raise
    logger.info(
        "ray_runtime_initialized",
        mode="cluster" if address else "local",
        address=address,
        namespace=config.ray.namespace,
    )
    return True


def _verify_ray_runtime(ray_runtime: _RayRuntime) -> None:
    """Keeps broker consumers hidden until the raylet survives startup."""
    ray_runtime.get(ray_runtime.remote(_ray_runtime_probe).remote())
    time.sleep(5.0)
    ray_runtime.get(ray_runtime.remote(_ray_runtime_probe).remote())


def _ray_runtime_probe() -> bool:
    """Returns from a scheduled worker only when Ray can execute tasks."""
    return True


def _resolve_ray_address(config: VisionConfig) -> str | None:
    """Resolves a validated deployment override before the YAML value."""
    environment_address = os.getenv("RAY_ADDRESS")
    if environment_address is None or not environment_address.strip():
        return config.ray.address
    return type(config.ray)(address=environment_address).address


def _shutdown_ray() -> None:
    """Closes the Ray Client or embedded runtime outside the event loop."""
    _load_ray_driver().shutdown()


def _create_actor_pool(
    config: VisionConfig,
    pipelines: Sequence[VisionConfig],
    resource: ResourceClass,
) -> Sequence[ActorHandle]:
    """Creates named actors whose process-local dependencies remain warm."""
    from galadril_vision.actors.processor import VisionCommandProcessor
    from galadril_vision.actors.worker import RayPipelineActor
    from galadril_vision.connectors.version import (
        build_vision_gol_runtime,
    )

    handles: list[ActorHandle] = []
    telemetry = {
        "enabled": config.telemetry.enabled,
        "service_name": "galadril-vision",
        "environment": config.telemetry.environment,
        "version": config.telemetry.version,
        "otlp_endpoint": config.telemetry.otlp_endpoint,
        "otlp_insecure": config.telemetry.otlp_insecure,
    }
    for index in range(config.ray.actor_replicas):
        options: dict[str, object] = {
            "name": f"{config.name}-{resource.value}-{index}",
            "namespace": config.ray.namespace,
            "get_if_exists": True,
            "max_concurrency": 1,
            "num_cpus": 1,
        }
        if resource is ResourceClass.GPU:
            gpu_requirement = _gpu_actor_requirement(config)
            if gpu_requirement > 0:
                options["num_gpus"] = gpu_requirement
        handle = RayPipelineActor.options(**options).remote(
            VisionCommandProcessor(
                pipelines,
                ontology_runtime=build_vision_gol_runtime(
                    config.gol_gateway_endpoint,
                    worker_key_path=config.gol_worker_key_path,
                ),
            ),
            telemetry,
        )
        handles.append(cast(ActorHandle, cast(object, handle)))
    return tuple(handles)


def _gpu_actor_requirement(config: VisionConfig) -> float:
    """Selects GPU scheduling demand without blocking CPU-only local systems."""
    configured = config.ray.gpu_actor_num_gpus
    if configured is not None:
        return configured
    if _resolve_ray_address(config) is not None:
        return 1.0

    import ray

    cluster_resources = cast(
        Callable[[], Mapping[str, object]], ray.cluster_resources
    )
    raw_gpu = cluster_resources().get("GPU", 0.0)
    detected = float(raw_gpu) if isinstance(raw_gpu, (int, float)) else 0.0
    return min(1.0, detected)


def _publication_gate(config: VisionConfig) -> GatewayPublicationGate:
    """Only bootstrap credentials can reach the worker-only release endpoint."""
    return GatewayPublicationGate(
        config,
        GolRuntimeManager(
            GatewayGolClient(
                config.gol_gateway_endpoint,
                worker_key_path=config.gol_worker_key_path,
            )
        ),
    )
