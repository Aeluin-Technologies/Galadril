"""Unit tests for FastStream application wiring and Avro decoding."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from typing import Protocol
from unittest.mock import AsyncMock, MagicMock

import pytest
from confluent_kafka.schema_registry import AsyncSchemaRegistryClient
from faststream.confluent import KafkaBroker
from faststream.message import StreamMessage
from faststream.specification.asyncapi.v3_0_0.schema import ApplicationSchema
from galadril_vision.common.config import VisionConfig
from galadril_vision.streaming.app import (
    ServiceRole,
    build_stream_app,
    faststream_logger,
)
from galadril_vision.streaming.codec import AvroMessageDecoder


class _AppLifecycle(Protocol):
    def lifespan_context(self) -> AbstractAsyncContextManager[None]: ...


def _app_lifespan(app: _AppLifecycle) -> AbstractAsyncContextManager[None]:
    return app.lifespan_context()


async def _idle_outbox(*, conn: object, stop_event: asyncio.Event) -> None:
    await stop_event.wait()


class _RuntimeDependencies:
    """Records observable calls at the PostgreSQL, Kafka, and Ray boundaries."""

    def __init__(self) -> None:
        self.connect = AsyncMock()
        self.close = AsyncMock()
        self.connection = object()
        self.open_maintenance = AsyncMock(return_value=self.connection)
        self.close_maintenance = AsyncMock(return_value=False)
        self.flush = AsyncMock(side_effect=_idle_outbox)
        self.broker_start = AsyncMock()
        self.broker_stop = AsyncMock()
        self.ray_initialized = MagicMock(return_value=True)
        self.ray_init = MagicMock()
        self.ray_shutdown = MagicMock()
        self.ray_schedule = MagicMock(return_value="scheduled-probe")
        self.ray_bind = MagicMock(
            return_value=SimpleNamespace(remote=self.ray_schedule)
        )
        self.ray_get = MagicMock(return_value=True)
        self.ray_resources = MagicMock(return_value={})
        self.ray_sleep = MagicMock()
        self.actor_options = MagicMock(
            return_value=SimpleNamespace(
                remote=MagicMock(return_value=object())
            )
        )


@pytest.fixture
def dependencies(monkeypatch: pytest.MonkeyPatch) -> _RuntimeDependencies:
    """Stand in for drivers only, leaving the FastStream lifecycle in control."""
    drivers = _RuntimeDependencies()
    connection_context = MagicMock(
        __aenter__=drivers.open_maintenance,
        __aexit__=drivers.close_maintenance,
    )
    postgres = SimpleNamespace(
        connect=drivers.connect,
        close=drivers.close,
        maintenance_connection=MagicMock(return_value=connection_context),
    )
    ray = SimpleNamespace(
        is_initialized=drivers.ray_initialized,
        init=drivers.ray_init,
        shutdown=drivers.ray_shutdown,
        remote=drivers.ray_bind,
        get=drivers.ray_get,
        cluster_resources=drivers.ray_resources,
    )
    monkeypatch.setattr(
        "galadril_vision.streaming.app.PostgresClient",
        MagicMock(return_value=postgres),
    )
    monkeypatch.setattr(
        "galadril_vision.streaming.app.AuthzOutboxFlusher",
        MagicMock(return_value=SimpleNamespace(run_forever=drivers.flush)),
    )
    monkeypatch.setattr(
        "galadril_vision.actors.worker.RayPipelineActor",
        SimpleNamespace(options=drivers.actor_options),
    )
    monkeypatch.setitem(sys.modules, "ray", ray)
    monkeypatch.setattr(
        "galadril_vision.streaming.app.time",
        SimpleNamespace(perf_counter=perf_counter, sleep=drivers.ray_sleep),
    )
    monkeypatch.setattr(KafkaBroker, "start", drivers.broker_start)
    monkeypatch.setattr(KafkaBroker, "stop", drivers.broker_stop)
    monkeypatch.setenv("PYTHONPATH", os.environ.get("PYTHONPATH", ""))
    monkeypatch.delenv("RAY_ADDRESS", raising=False)
    return drivers


def test_runtime_platform_module_is_not_the_repository_namespace() -> None:
    """SDK transports need the standard library, not pytest's synthetic parent."""
    import platform

    assert callable(getattr(platform, "system", None)), vars(platform)


@pytest.fixture
def anyio_backend() -> str:
    """Runs decoder tests on the production asyncio backend."""
    return "asyncio"


class _Resolver:
    """Resolves every test schema to one configured source."""

    def __init__(self) -> None:
        self.registry_client = AsyncSchemaRegistryClient(
            {"url": "http://unused"}
        )
        self.closed = False

    async def resolve_event_type(self, raw_bytes: bytes) -> str:
        assert raw_bytes == b"avro-wire"
        return "image_source"

    async def close(self) -> None:
        await self.registry_client.aclose()
        self.closed = True


class _Deserializer:
    """Returns an Avro logical timestamp to exercise JSON normalization."""

    async def __call__(self, data: bytes, context: object) -> dict[str, object]:
        del context
        assert data == b"avro-wire"
        return {
            "id": "record-1",
            "timestamp": datetime(2026, 1, 1, tzinfo=UTC),
            "observations": [
                {"timestamp": datetime(2026, 1, 2), "value": None},
                {"timestamp": None, "value": 0.125},
            ],
        }


class _RawMessage:
    """Supplies one Kafka topic and its wire-format headers."""

    def __init__(self, headers: list[tuple[str, bytes | None]]) -> None:
        self._headers = headers

    def topic(self) -> str:
        return "raw"

    def headers(self) -> list[tuple[str, bytes | None]]:
        return self._headers


async def _deserializer_factory(
    client: AsyncSchemaRegistryClient,
) -> _Deserializer:
    assert client is not None
    return _Deserializer()


def _config(*, name: str = "vision", scheduled: bool = False) -> VisionConfig:
    """Creates a minimal application configuration with real schema paths."""
    pipeline = (
        {
            "step": "causal",
            "type": "causal",
            "input_from": ["image_source"],
            "params": {"trigger": "cron", "cron": "0 * * * *"},
        }
        if scheduled
        else {
            "step": "infer",
            "type": "inference",
            "model": "models.Face",
            "input_from": ["image_source"],
        }
    )
    return VisionConfig.model_validate(
        {
            "name": name,
            "runtime_tenant_id": "tenant_a" if scheduled else None,
            "connectors": {
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://localhost:8081",
                    "consumer_group": "test",
                },
                "s3": {
                    "endpoint": "http://localhost:9000",
                    "access_key": "test",
                    "secret_key": "test",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "test",
                    "host": "localhost:5432",
                    "user": "test",
                    "password": "test",
                },
                "spicedb": {
                    "endpoint": "localhost:50051",
                    "token": "test",
                },
            },
            "sources": [
                {
                    "id": "image_source",
                    "topic": "raw",
                    "match_pattern": ".*",
                    "schema_path": "schemas/avro/image.avsc",
                }
            ],
            "pipeline": [pipeline],
        }
    )


@pytest.mark.anyio
async def test_avro_decoder_normalizes_logical_types_once() -> None:
    """Ensures decoded Avro enters Pydantic as a plain JSON contract."""
    resolver = _Resolver()
    decoder = AvroMessageDecoder(
        sources=[],
        schema_registry_url="http://unused",
        resolver=resolver,
        deserializer_factory=_deserializer_factory,
    )
    message = StreamMessage(
        raw_message=_RawMessage(
            [
                ("galadril-tenant-id", b"tenant_a"),
                ("galadril-pipeline-id", b"daily"),
                ("galadril-pipeline-revision", b"revision_a"),
            ]
        ),
        body=b"avro-wire",
    )

    decoded = await decoder(message)
    await decoder.close()

    assert decoded["source_id"] == "image_source"
    assert decoded["tenant_id"] == "tenant_a"
    assert decoded["pipeline_id"] == "daily"
    assert decoded["revision_id"] == "revision_a"
    payload = decoded["payload"]
    assert isinstance(payload, dict)
    assert payload["timestamp"] == "2026-01-01T00:00:00+00:00"
    assert payload["observations"] == [
        {"timestamp": "2026-01-02T00:00:00+00:00", "value": None},
        {"timestamp": None, "value": 0.125},
    ]
    assert resolver.closed is True


@pytest.mark.anyio
@pytest.mark.parametrize(
    "headers, message",
    [
        ([], "missing immutable pipeline identity"),
        (
            [
                ("galadril-tenant-id", b"tenant_a"),
                ("galadril-tenant-id", b"tenant_b"),
                ("galadril-pipeline-id", b"daily"),
                ("galadril-pipeline-revision", b"revision_a"),
            ],
            "duplicated",
        ),
        (
            [
                ("galadril-tenant-id", b"\xff"),
                ("galadril-pipeline-id", b"daily"),
                ("galadril-pipeline-revision", b"revision_a"),
            ],
            "not UTF-8",
        ),
        (
            [
                ("galadril-tenant-id", None),
                ("galadril-pipeline-id", b"daily"),
                ("galadril-pipeline-revision", b"revision_a"),
            ],
            "empty",
        ),
    ],
)
async def test_pipeline_identity_headers_fail_closed(
    headers: list[tuple[str, bytes | None]], message: str
) -> None:
    """Rejects incomplete, ambiguous, or malformed immutable identities."""
    decoder = AvroMessageDecoder(
        sources=[],
        schema_registry_url="http://unused",
        resolver=_Resolver(),
        deserializer_factory=_deserializer_factory,
    )
    stream_message = StreamMessage(
        raw_message=_RawMessage(headers), body=b"avro-wire"
    )

    try:
        with pytest.raises(ValueError, match=message):
            await decoder(stream_message)
    finally:
        await decoder.close()


@pytest.mark.parametrize(
    ("role", "expected_topics"),
    [
        (ServiceRole.INGRESS, {"raw"}),
        (ServiceRole.CPU, {"pipeline.commands.cpu.v1"}),
        (ServiceRole.GPU, {"pipeline.commands.gpu.v1"}),
        (ServiceRole.CAUSAL, {"pipeline.commands.causal.v1"}),
        (
            ServiceRole.ALL,
            {
                "raw",
                "pipeline.commands.cpu.v1",
                "pipeline.commands.gpu.v1",
                "pipeline.commands.causal.v1",
            },
        ),
    ],
)
def test_app_registers_the_topics_owned_by_its_role(
    role: ServiceRole, expected_topics: set[str]
) -> None:
    """Keeps ingress and execution-class subscriptions isolated by role."""
    app = build_stream_app(_config(), role=role)
    broker = app.broker
    assert isinstance(broker, KafkaBroker)
    assert len(broker.subscribers) == len(expected_topics)
    schema = app.schema.to_specification()
    assert isinstance(schema, ApplicationSchema)
    assert {
        channel.address for channel in schema.channels.values()
    } == expected_topics
    assert app.logger is faststream_logger
    assert isinstance(app.logger, logging.Logger)


@pytest.mark.anyio
async def test_app_lifespan_owns_authz_worker_lifecycle(
    dependencies: _RuntimeDependencies,
) -> None:
    """Keeps the outbox between broker startup and broker shutdown."""
    phases: list[str] = []

    async def connect(*, initialize_database_infrastructure: bool) -> None:
        assert initialize_database_infrastructure
        phases.append("database connected")

    async def start_broker() -> None:
        phases.append("broker started")

    async def flush(*, conn: object, stop_event: asyncio.Event) -> None:
        assert conn is dependencies.connection
        phases.append("outbox started")
        await stop_event.wait()
        phases.append("outbox stopped")

    async def stop_broker() -> None:
        phases.append("broker stopped")

    async def close() -> None:
        phases.append("database closed")

    dependencies.connect.side_effect = connect
    dependencies.broker_start.side_effect = start_broker
    dependencies.flush.side_effect = flush
    dependencies.broker_stop.side_effect = stop_broker
    dependencies.close.side_effect = close

    app = build_stream_app(_config(), role=ServiceRole.CPU)
    async with _app_lifespan(app):
        await app.start()
        await app.stop()

    assert phases == [
        "database connected",
        "broker started",
        "outbox started",
        "outbox stopped",
        "broker stopped",
        "database closed",
    ]


@pytest.mark.anyio
async def test_failing_timer_does_not_skip_peer_drain_or_broker_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reports the timer error after its healthy peer and Kafka stop."""
    phases: list[str] = []
    starts = 0
    both_started = asyncio.Event()

    async def run_timer(_timer: object, stop: asyncio.Event) -> None:
        nonlocal starts
        starts += 1
        first = starts == 1
        if not first:
            both_started.set()
        await stop.wait()
        if first:
            raise RuntimeError("fixture timer failed")
        await asyncio.sleep(0)
        phases.append("peer drained")

    async def start_broker(_broker: KafkaBroker) -> None:
        return None

    async def stop_broker(_broker: KafkaBroker) -> None:
        phases.append("broker stopped")

    monkeypatch.setattr(
        "galadril_vision.streaming.app.CronCommandPublisher.run", run_timer
    )
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)
    first = _config(name="first", scheduled=True)
    second = _config(name="second", scheduled=True)
    app = build_stream_app(
        first, role=ServiceRole.INGRESS, pipelines=(first, second)
    )

    with pytest.raises(RuntimeError, match="fixture timer failed"):
        async with _app_lifespan(app):
            await app.start()
            await asyncio.wait_for(both_started.wait(), timeout=1)
            await app.stop()

    assert phases == ["peer drained", "broker stopped"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("cancelled", "broker_cleanup_fails"),
    [(False, False), (True, False), (True, True)],
)
async def test_app_run_stops_broker_once_after_cron_drains(
    monkeypatch: pytest.MonkeyPatch,
    cancelled: bool,
    broker_cleanup_fails: bool,
) -> None:
    """Keeps Kafka available until cron drains, including caller cancellation."""
    phases: list[str] = []
    timer_started = asyncio.Event()

    async def start_broker(_broker: KafkaBroker) -> None:
        phases.append("broker started")

    async def stop_broker(_broker: KafkaBroker) -> None:
        phases.append("broker stopped")
        if broker_cleanup_fails:
            raise RuntimeError("fixture broker cleanup failed")

    async def run_timer(_publisher: object, stopped: asyncio.Event) -> None:
        phases.append("timer started")
        timer_started.set()
        try:
            await stopped.wait()
        finally:
            phases.append("timer drained")

    async def close_decoder(_decoder: AvroMessageDecoder) -> None:
        phases.append("decoder closed")

    monkeypatch.setattr("faststream.app.set_exit", MagicMock())
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)
    monkeypatch.setattr(
        "galadril_vision.streaming.app.CronCommandPublisher.run", run_timer
    )
    monkeypatch.setattr(AvroMessageDecoder, "close", close_decoder)
    app = build_stream_app(_config(scheduled=True), role=ServiceRole.INGRESS)

    async with asyncio.TaskGroup() as serving_tasks:
        serve = serving_tasks.create_task(app.run(sleep_time=0.01))
        await asyncio.wait_for(timer_started.wait(), timeout=1)
        if cancelled:
            serve.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(serve, timeout=1)
        else:
            app.exit()
            await asyncio.wait_for(serve, timeout=1)

    assert phases == [
        "broker started",
        "timer started",
        "timer drained",
        "broker stopped",
        "decoder closed",
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("exceptional_exit", [False, True])
async def test_lifespan_drains_inflight_timer_before_releasing_resources(
    monkeypatch: pytest.MonkeyPatch,
    exceptional_exit: bool,
) -> None:
    """Cancels and joins a stuck publication on normal and exceptional exit."""
    phases: list[str] = []
    timer_started = asyncio.Event()
    release_timer = asyncio.Event()

    async def run_timer(_timer: object, stop: asyncio.Event) -> None:
        timer_started.set()
        try:
            await stop.wait()
            await release_timer.wait()
        finally:
            phases.append("timer drained")

    async def start_broker(_broker: KafkaBroker) -> None:
        return None

    async def stop_broker(_broker: KafkaBroker) -> None:
        phases.append("broker stopped")

    async def close_decoder(_decoder: AvroMessageDecoder) -> None:
        phases.append("decoder closed")

    monkeypatch.setattr(
        "galadril_vision.streaming.app.CronCommandPublisher.run", run_timer
    )
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)
    monkeypatch.setattr(AvroMessageDecoder, "close", close_decoder)
    monkeypatch.setattr(
        "galadril_vision.streaming.app._BACKGROUND_DRAIN_TIMEOUT_SECONDS",
        0.01,
        raising=False,
    )
    app = build_stream_app(_config(scheduled=True), role=ServiceRole.INGRESS)

    async def run_lifespan() -> None:
        async with _app_lifespan(app):
            await app.start()
            await timer_started.wait()
            if exceptional_exit:
                raise RuntimeError("fixture lifespan failed")
            await app.stop()

    try:
        if exceptional_exit:
            with pytest.raises(RuntimeError, match="fixture lifespan failed"):
                await asyncio.wait_for(run_lifespan(), timeout=1)
        else:
            await asyncio.wait_for(run_lifespan(), timeout=1)
        assert phases == ["timer drained", "broker stopped", "decoder closed"]
    finally:
        release_timer.set()


@pytest.mark.anyio
@pytest.mark.parametrize("run_shutdown_hooks", [False, True])
async def test_app_lifespan_releases_resources_when_outbox_shutdown_fails(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: _RuntimeDependencies,
    run_shutdown_hooks: bool,
) -> None:
    shutdown: list[str] = []

    async def flush(*, conn: object, stop_event: asyncio.Event) -> None:
        await stop_event.wait()
        shutdown.append("outbox")
        raise RuntimeError("fixture outbox failed")

    async def stop_broker() -> None:
        shutdown.append("broker")

    async def close_decoder(_decoder: object) -> None:
        shutdown.append("decoder")

    async def close_database() -> None:
        shutdown.append("database")

    dependencies.flush.side_effect = flush
    dependencies.broker_stop.side_effect = stop_broker
    dependencies.close.side_effect = close_database
    monkeypatch.setattr(AvroMessageDecoder, "close", close_decoder)

    app = build_stream_app(_config(), role=ServiceRole.ALL)
    with pytest.raises(RuntimeError, match="fixture outbox failed"):
        async with _app_lifespan(app):
            await app.start()
            if run_shutdown_hooks:
                await app.stop()

    assert shutdown == ["outbox", "broker", "decoder", "database"]


@pytest.mark.anyio
async def test_app_closes_started_broker_when_outbox_startup_fails(
    dependencies: _RuntimeDependencies,
) -> None:
    phases: list[str] = []

    async def start_broker() -> None:
        phases.append("broker started")

    async def open_maintenance() -> object:
        raise RuntimeError("fixture outbox startup failed")

    async def stop_broker() -> None:
        phases.append("broker stopped")
        raise RuntimeError("fixture broker cleanup failed")

    dependencies.broker_start.side_effect = start_broker
    dependencies.open_maintenance.side_effect = open_maintenance
    dependencies.broker_stop.side_effect = stop_broker

    app = build_stream_app(_config(), role=ServiceRole.CPU)
    with pytest.raises(RuntimeError, match="fixture outbox startup failed"):
        async with _app_lifespan(app):
            await app.start()

    assert phases == ["broker started", "broker stopped"]
    dependencies.flush.assert_not_awaited()


@pytest.mark.anyio
async def test_lifespan_closes_a_partially_started_broker(
    dependencies: _RuntimeDependencies,
) -> None:
    """Releases broker resources when Kafka raises during its own startup."""
    dependencies.broker_start.side_effect = OSError(
        "fixture Kafka startup failed"
    )
    app = build_stream_app(_config(), role=ServiceRole.CPU)

    with pytest.raises(OSError, match="fixture Kafka startup failed"):
        async with _app_lifespan(app):
            await app.start()

    dependencies.broker_stop.assert_awaited_once_with()
    dependencies.open_maintenance.assert_not_awaited()
    dependencies.close.assert_awaited_once_with()


@pytest.mark.anyio
async def test_runtime_releases_postgres_when_ray_shutdown_fails(
    dependencies: _RuntimeDependencies,
) -> None:
    dependencies.ray_initialized.return_value = False
    dependencies.ray_shutdown.side_effect = RuntimeError(
        "fixture Ray shutdown failed"
    )
    app = build_stream_app(_config(), role=ServiceRole.CPU)
    with pytest.raises(RuntimeError, match="fixture Ray shutdown failed"):
        async with _app_lifespan(app):
            dependencies.close.assert_not_awaited()

    dependencies.ray_shutdown.assert_called_once_with()
    dependencies.close.assert_awaited_once_with()


@pytest.mark.anyio
@pytest.mark.parametrize("metrics_port", [None, "18089"])
async def test_ray_initializes_process_local_runtime_without_dashboard(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: _RuntimeDependencies,
    metrics_port: str | None,
) -> None:
    """Starts embedded Ray when neither environment nor YAML has an address."""
    dependencies.ray_initialized.return_value = False
    if metrics_port:
        monkeypatch.setenv("RAY_METRICS_EXPORT_PORT", metrics_port)
    else:
        monkeypatch.delenv("RAY_METRICS_EXPORT_PORT", raising=False)

    app = build_stream_app(_config(), role=ServiceRole.CPU)
    async with _app_lifespan(app):
        dependencies.ray_shutdown.assert_not_called()

    dependencies.ray_init.assert_called_once_with(
        address=None,
        num_cpus=None,
        num_gpus=None,
        namespace="galadril",
        include_dashboard=False,
        ignore_reinit_error=True,
        log_to_driver=False,
        _system_config={"agent_register_timeout_ms": 120_000},
        _metrics_export_port=int(metrics_port) if metrics_port else None,
    )
    dependencies.ray_shutdown.assert_called_once_with()


@pytest.mark.anyio
async def test_ray_probe_failure_releases_new_runtime(
    dependencies: _RuntimeDependencies,
) -> None:
    dependencies.ray_initialized.return_value = False
    dependencies.ray_get.side_effect = RuntimeError("Ray probe failed")
    app = build_stream_app(_config(), role=ServiceRole.CPU)

    with pytest.raises(RuntimeError, match="Ray probe failed"):
        async with _app_lifespan(app):
            await app.start()

    dependencies.ray_shutdown.assert_called_once_with()
    dependencies.close.assert_awaited_once_with()
    dependencies.actor_options.assert_not_called()
    dependencies.broker_start.assert_not_awaited()


@pytest.mark.anyio
async def test_ray_readiness_requires_two_successful_driver_probes(
    dependencies: _RuntimeDependencies,
) -> None:
    """Prevents a newly started raylet from exposing broker consumers early."""
    dependencies.ray_initialized.return_value = False
    dependencies.ray_schedule.side_effect = ("first", "second")
    app = build_stream_app(_config(), role=ServiceRole.CPU)

    async with _app_lifespan(app):
        dependencies.broker_start.assert_not_awaited()
        assert dependencies.ray_bind.call_count == 2
        assert dependencies.ray_schedule.call_count == 2
        assert dependencies.ray_get.call_args_list == [
            (("first",), {}),
            (("second",), {}),
        ]
        dependencies.ray_sleep.assert_called_once_with(5.0)

        await app.start()
        await app.stop()


@pytest.mark.anyio
async def test_runtime_initializes_embedded_ray_on_the_main_thread(
    dependencies: _RuntimeDependencies,
) -> None:
    """Keeps Ray's process and signal lifecycle on its owning main thread."""
    from threading import current_thread, main_thread

    def initialize(**_options: object) -> None:
        assert current_thread() is main_thread()

    dependencies.ray_initialized.return_value = False
    dependencies.ray_init.side_effect = initialize
    app = build_stream_app(_config(), role=ServiceRole.CPU)
    async with _app_lifespan(app):
        dependencies.ray_init.assert_called_once()


@pytest.mark.anyio
async def test_authz_worker_acquires_maintenance_connection_before_ready(
    dependencies: _RuntimeDependencies,
) -> None:
    """Prevents an unobserved background connection failure after startup."""
    maintenance_entered = asyncio.Event()
    maintenance_ready = asyncio.Event()
    outbox_running = asyncio.Event()

    async def open_maintenance() -> object:
        maintenance_entered.set()
        await maintenance_ready.wait()
        return dependencies.connection

    async def flush(*, conn: object, stop_event: asyncio.Event) -> None:
        assert conn is dependencies.connection
        outbox_running.set()
        await stop_event.wait()

    dependencies.open_maintenance.side_effect = open_maintenance
    dependencies.flush.side_effect = flush
    app = build_stream_app(_config(), role=ServiceRole.CPU)

    async with _app_lifespan(app):
        async with asyncio.TaskGroup() as startup_tasks:
            startup = startup_tasks.create_task(app.start())
            try:
                await asyncio.wait_for(maintenance_entered.wait(), timeout=1)
                dependencies.broker_start.assert_awaited_once_with()
                dependencies.flush.assert_not_awaited()
                assert not startup.done()
            finally:
                maintenance_ready.set()
        await asyncio.wait_for(outbox_running.wait(), timeout=1)
        await app.stop()

    dependencies.open_maintenance.assert_awaited_once_with()
    dependencies.flush.assert_awaited_once()
    dependencies.close_maintenance.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancelled_authz_startup_stops_background_worker(
    dependencies: _RuntimeDependencies, cleanup_fails: bool
) -> None:
    """Prevents a cancelled startup from leaving an orphaned authz flusher."""
    entered = asyncio.Event()
    released = asyncio.Event()

    async def open_maintenance() -> object:
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            released.set()
            if cleanup_fails:
                raise OSError("fixture connection cleanup failed")
        return dependencies.connection

    dependencies.open_maintenance.side_effect = open_maintenance
    app = build_stream_app(_config(), role=ServiceRole.CPU)

    async with _app_lifespan(app):
        async with asyncio.TaskGroup() as startup_tasks:
            startup = startup_tasks.create_task(app.start())
            try:
                await asyncio.wait_for(entered.wait(), timeout=1)
            finally:
                startup.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await startup
            assert released.is_set()
            dependencies.broker_stop.assert_awaited_once_with()
            dependencies.flush.assert_not_awaited()
    dependencies.close.assert_awaited_once_with()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("environment_address", "configured_address", "expected_address"),
    [
        (
            "ray://vision-ray-head-svc:10001",
            None,
            "ray://vision-ray-head-svc:10001",
        ),
        (
            "",
            "ray://configured-ray-head-svc:10001",
            "ray://configured-ray-head-svc:10001",
        ),
    ],
)
async def test_ray_connects_to_cluster_without_local_resources(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: _RuntimeDependencies,
    environment_address: str,
    configured_address: str | None,
    expected_address: str,
) -> None:
    """Resolves the cluster address without starting local workers or dashboard."""
    dependencies.ray_initialized.return_value = False
    config = _config()
    config.ray.address = configured_address
    monkeypatch.setenv("RAY_ADDRESS", environment_address)

    app = build_stream_app(config, role=ServiceRole.CPU)
    async with _app_lifespan(app):
        dependencies.ray_shutdown.assert_not_called()

    dependencies.ray_init.assert_called_once_with(
        address=expected_address,
        namespace="galadril",
        ignore_reinit_error=True,
        log_to_driver=False,
    )
    dependencies.ray_shutdown.assert_called_once_with()


@pytest.mark.anyio
async def test_local_gpu_actor_uses_cpu_when_ray_detects_no_gpu(
    dependencies: _RuntimeDependencies,
) -> None:
    """Keeps the single Compose worker runnable on CPU-only small systems."""
    dependencies.ray_resources.return_value = {"CPU": 4.0}
    app = build_stream_app(_config(), role=ServiceRole.GPU)
    async with _app_lifespan(app):
        dependencies.actor_options.assert_called_once_with(
            name="vision-gpu-0",
            namespace="galadril",
            get_if_exists=True,
            max_concurrency=1,
            num_cpus=1,
        )
    dependencies.ray_resources.assert_called_once_with()


@pytest.mark.anyio
async def test_cluster_gpu_actor_requests_autoscalable_gpu(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: _RuntimeDependencies,
) -> None:
    """Creates logical GPU demand when dispatching against External Ray."""
    monkeypatch.setenv("RAY_ADDRESS", "ray://vision-ray-head-svc:10001")

    app = build_stream_app(_config(), role=ServiceRole.GPU)
    async with _app_lifespan(app):
        dependencies.actor_options.assert_called_once_with(
            name="vision-gpu-0",
            namespace="galadril",
            get_if_exists=True,
            max_concurrency=1,
            num_cpus=1,
            num_gpus=1.0,
        )
    dependencies.ray_resources.assert_not_called()


@pytest.mark.anyio
async def test_embedded_ray_children_use_the_driver_dependency_paths(
    monkeypatch: pytest.MonkeyPatch,
    dependencies: _RuntimeDependencies,
) -> None:
    dependencies.ray_initialized.return_value = False
    app = build_stream_app(_config(), role=ServiceRole.CPU)
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join(["/e2e/site-packages", "", "/bundle/site-packages"]),
    )
    monkeypatch.setattr(
        sys,
        "path",
        ["/bundle/site-packages", "/stdlib", "", "/bundle/site-packages"],
    )
    async with _app_lifespan(app):
        assert os.environ["PYTHONPATH"] == os.pathsep.join(
            ["/bundle/site-packages", "/stdlib", "/e2e/site-packages"]
        )


@pytest.mark.anyio
async def test_embedded_ray_child_imports_configured_models_after_bundled_wheels(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    dependencies: _RuntimeDependencies,
) -> None:
    """Isolated drivers must retain deployment modules in child interpreters."""
    dependencies.ray_initialized.return_value = False
    app = build_stream_app(_config(), role=ServiceRole.CPU)
    bundle = tmp_path / "bundle"
    extension = tmp_path / "extension"
    bundle.mkdir()
    extension.mkdir()
    (bundle / "fixture_dependency.py").write_text('VERSION = "bundled"\n')
    (extension / "fixture_dependency.py").write_text('VERSION = "stale"\n')
    (extension / "fixture_model.py").write_text("NAME = 'configured_model'\n")
    monkeypatch.setattr(sys, "path", [str(bundle), *sys.path])
    monkeypatch.setenv("PYTHONPATH", str(extension))

    async with _app_lifespan(app):
        pass
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import fixture_model, fixture_dependency; print(fixture_model.NAME, fixture_dependency.VERSION)",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert child.stdout.strip() == "configured_model bundled"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=prepend"]))
