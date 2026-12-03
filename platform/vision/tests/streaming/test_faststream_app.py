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
from typing import Protocol
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from confluent_kafka.schema_registry import AsyncSchemaRegistryClient
from faststream.confluent import KafkaBroker
from faststream.message import StreamMessage
from galadril_pipeline.events import ResourceClass
from galadril_vision.common.config import VisionConfig
from galadril_vision.streaming.app import (
    ServiceRole,
    _gpu_actor_requirement,
    _initialize_ray,
    _Runtime,
    _verify_ray_runtime,
    build_stream_app,
    faststream_logger,
)
from galadril_vision.streaming.codec import AvroMessageDecoder


class _AppLifecycle(Protocol):
    def lifespan_context(self) -> AbstractAsyncContextManager[None]: ...


def _app_lifespan(app: _AppLifecycle) -> AbstractAsyncContextManager[None]:
    return app.lifespan_context()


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


def test_app_registers_role_specific_and_unified_subscribers() -> None:
    """Supports split KubeRay deployments and one unified local process."""
    ingress = build_stream_app(
        _config(),
        role=ServiceRole.INGRESS,
    )
    gpu = build_stream_app(
        _config(),
        role=ServiceRole.GPU,
    )
    unified = build_stream_app(
        _config(),
        role=ServiceRole.ALL,
    )

    assert ingress.broker is not None
    assert gpu.broker is not None
    assert unified.broker is not None
    assert len(ingress.broker._subscribers) == 1
    assert len(gpu.broker._subscribers) == 1
    assert len(unified.broker._subscribers) == 4
    assert ingress.logger is faststream_logger
    assert isinstance(ingress.logger, logging.Logger)


@pytest.mark.anyio
async def test_app_lifespan_owns_authz_worker_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps the outbox between broker startup and broker shutdown."""
    phases: list[str] = []

    async def start_runtime(_runtime: object, _publisher: object) -> None:
        phases.append("runtime started")

    async def start_broker(_broker: object) -> None:
        phases.append("broker started")

    async def start_outbox(_runtime: object, _publisher: object) -> None:
        phases.append("outbox started")

    async def stop_outbox(_runtime: object) -> None:
        if "outbox stopped" not in phases:
            phases.append("outbox stopped")

    async def stop_broker(_broker: object) -> None:
        phases.append("broker stopped")

    async def close_runtime(_runtime: object) -> None:
        phases.append("runtime closed")

    monkeypatch.setattr(_Runtime, "start", start_runtime)
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(_Runtime, "start_background", start_outbox)
    monkeypatch.setattr(_Runtime, "stop_background", stop_outbox)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)
    monkeypatch.setattr(_Runtime, "close", close_runtime)

    app = build_stream_app(_config(), role=ServiceRole.CPU)
    async with _app_lifespan(app):
        await app.start()
        await app.stop()

    assert phases == [
        "runtime started",
        "broker started",
        "outbox started",
        "outbox stopped",
        "broker stopped",
        "runtime closed",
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
        expected = ["timer drained", "decoder closed"]
        if not exceptional_exit:
            expected.insert(1, "broker stopped")
        assert phases == expected
    finally:
        release_timer.set()


@pytest.mark.anyio
@pytest.mark.parametrize("broker_started", [False, True])
async def test_app_lifespan_releases_resources_when_outbox_shutdown_fails(
    monkeypatch: pytest.MonkeyPatch,
    broker_started: bool,
) -> None:
    shutdown: list[str] = []

    async def start(_runtime: object, _broker: object) -> None:
        return None

    async def stop_outbox(_runtime: object) -> None:
        if "outbox" not in shutdown:
            shutdown.append("outbox")
            raise RuntimeError("fixture outbox failed")

    async def start_broker(_broker: object) -> None:
        return None

    async def stop_broker(_broker: object) -> None:
        shutdown.append("broker")

    async def close_decoder(_decoder: object) -> None:
        shutdown.append("decoder")

    async def close_runtime(_runtime: object) -> None:
        shutdown.append("runtime")

    monkeypatch.setattr(_Runtime, "start", start)
    monkeypatch.setattr(_Runtime, "start_background", start)
    monkeypatch.setattr(_Runtime, "stop_background", stop_outbox)
    monkeypatch.setattr(AvroMessageDecoder, "close", close_decoder)
    monkeypatch.setattr(_Runtime, "close", close_runtime)
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)

    app = build_stream_app(_config(), role=ServiceRole.ALL)
    with pytest.raises(RuntimeError, match="fixture outbox failed"):
        async with _app_lifespan(app):
            if broker_started:
                await app.start()
                await app.stop()

    assert shutdown == (
        ["outbox", "broker", "decoder", "runtime"]
        if broker_started
        else ["outbox", "decoder", "runtime"]
    )


@pytest.mark.anyio
async def test_app_closes_started_broker_when_outbox_startup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phases: list[str] = []

    async def start_runtime(_runtime: object, _broker: object) -> None:
        return None

    async def start_broker(_broker: object) -> None:
        phases.append("broker started")

    async def start_outbox(_runtime: object, _broker: object) -> None:
        raise RuntimeError("fixture outbox startup failed")

    async def stop_broker(_broker: object) -> None:
        phases.append("broker stopped")
        raise RuntimeError("fixture broker cleanup failed")

    monkeypatch.setattr(_Runtime, "start", start_runtime)
    monkeypatch.setattr(_Runtime, "start_background", start_outbox)
    monkeypatch.setattr(KafkaBroker, "start", start_broker)
    monkeypatch.setattr(KafkaBroker, "stop", stop_broker)

    app = build_stream_app(_config(), role=ServiceRole.CPU)
    with pytest.raises(RuntimeError, match="fixture outbox startup failed"):
        async with _app_lifespan(app):
            await app.start()

    assert phases == ["broker started", "broker stopped"]


@pytest.mark.anyio
async def test_runtime_releases_postgres_when_ray_shutdown_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _Runtime(
        config=_config(),
        resources=(ResourceClass.CPU,),
        registry=MagicMock(configs=()),
        topics=MagicMock(),
        metrics=MagicMock(),
    )
    postgres = MagicMock()
    close = AsyncMock()
    postgres.close = close
    runtime.postgres = postgres
    runtime.ray_started = True

    def shutdown_ray() -> None:
        raise RuntimeError("fixture Ray shutdown failed")

    monkeypatch.setattr(
        "galadril_vision.streaming.app._shutdown_ray", shutdown_ray
    )
    with pytest.raises(RuntimeError, match="fixture Ray shutdown failed"):
        await runtime.close()

    close.assert_awaited_once_with()
    assert runtime.postgres is None


@pytest.mark.parametrize("metrics_port", [None, "18089"])
def test_ray_initializes_process_local_runtime_without_dashboard(
    monkeypatch: pytest.MonkeyPatch,
    metrics_port: str | None,
) -> None:
    """Starts embedded Ray when neither environment nor YAML has an address."""
    initialize = MagicMock()
    ray_module = MagicMock(
        init=initialize, is_initialized=MagicMock(return_value=False)
    )
    monkeypatch.delenv("RAY_ADDRESS", raising=False)
    if metrics_port:
        monkeypatch.setenv("RAY_METRICS_EXPORT_PORT", metrics_port)
    else:
        monkeypatch.delenv("RAY_METRICS_EXPORT_PORT", raising=False)

    with patch.dict(sys.modules, {"ray": ray_module}):
        started = _initialize_ray(_config())

    assert started is True
    initialize.assert_called_once_with(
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


def test_ray_probe_failure_releases_new_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shutdown = MagicMock()
    ray_module = MagicMock(
        shutdown=shutdown, is_initialized=MagicMock(return_value=False)
    )
    monkeypatch.delenv("RAY_ADDRESS", raising=False)
    monkeypatch.delenv("RAY_METRICS_EXPORT_PORT", raising=False)

    with (
        patch.dict(sys.modules, {"ray": ray_module}),
        patch(
            "galadril_vision.streaming.app._verify_ray_runtime",
            side_effect=RuntimeError("Ray probe failed"),
        ),
        pytest.raises(RuntimeError, match="Ray probe failed"),
    ):
        _initialize_ray(_config())

    shutdown.assert_called_once_with()


def test_ray_readiness_requires_two_successful_driver_probes() -> None:
    """Prevents a newly started raylet from exposing broker consumers early."""
    schedule_probe = MagicMock(side_effect=("first", "second"))
    bind_probe = MagicMock(return_value=MagicMock(remote=schedule_probe))
    get_result = MagicMock(side_effect=(True, True))
    ray_module = MagicMock(remote=bind_probe, get=get_result)

    with patch("galadril_vision.streaming.app.time.sleep") as sleep:
        _verify_ray_runtime(ray_module)

    assert bind_probe.call_count == 2
    assert schedule_probe.call_count == 2
    assert get_result.call_args_list == [
        (("first",), {}),
        (("second",), {}),
    ]
    sleep.assert_called_once_with(5.0)


@pytest.mark.anyio
async def test_runtime_initializes_embedded_ray_on_the_main_thread() -> None:
    """Keeps Ray's process and signal lifecycle on its owning main thread."""
    runtime = _Runtime(
        config=_config(),
        resources=(ResourceClass.CPU,),
        registry=MagicMock(configs=()),
        topics=MagicMock(),
        metrics=MagicMock(),
    )
    postgres = MagicMock()
    postgres.connect = AsyncMock()

    with (
        patch(
            "galadril_vision.streaming.app.PostgresClient",
            return_value=postgres,
        ),
        patch(
            "galadril_vision.streaming.app._initialize_ray",
            return_value=True,
        ) as initialize_ray,
        patch(
            "galadril_vision.streaming.app._create_actor_pool",
            return_value=(MagicMock(),),
        ),
        patch("galadril_vision.streaming.app.asyncio.to_thread") as to_thread,
    ):
        await runtime.start(MagicMock())

    initialize_ray.assert_called_once_with(runtime.config)
    to_thread.assert_not_called()


@pytest.mark.anyio
async def test_authz_worker_acquires_maintenance_connection_before_ready() -> (
    None
):
    """Prevents an unobserved background connection failure after startup."""
    runtime = _Runtime(
        config=_config(),
        resources=(ResourceClass.CPU,),
        registry=MagicMock(configs=()),
        topics=MagicMock(),
        metrics=MagicMock(),
    )
    connection = MagicMock()
    open_connection = AsyncMock(return_value=connection)
    close_connection = AsyncMock(return_value=None)
    connection_context = MagicMock(
        __aenter__=open_connection, __aexit__=close_connection
    )
    maintenance_connection = MagicMock(return_value=connection_context)
    runtime.postgres = MagicMock(maintenance_connection=maintenance_connection)

    async def run_until_stopped(
        *, conn: object, stop_event: asyncio.Event
    ) -> None:
        assert conn is connection
        await stop_event.wait()

    run_forever = AsyncMock(side_effect=run_until_stopped)
    flusher = MagicMock(run_forever=run_forever)

    with patch(
        "galadril_vision.streaming.app.AuthzOutboxFlusher",
        return_value=flusher,
    ):
        await runtime.start_background(MagicMock())
        maintenance_connection.assert_called_once_with()
        open_connection.assert_awaited_once_with()
        assert runtime.authz_task is not None
        assert not runtime.authz_task.done()
        await runtime.stop_background()

    run_forever.assert_awaited_once_with(
        conn=connection,
        stop_event=runtime.authz_stop,
    )
    close_connection.assert_awaited_once()


@pytest.mark.anyio
async def test_cancelled_authz_startup_stops_background_worker() -> None:
    """Prevents a cancelled startup from leaving an orphaned authz flusher."""
    runtime = _Runtime(
        config=_config(),
        resources=(ResourceClass.CPU,),
        registry=MagicMock(configs=()),
        topics=MagicMock(),
        metrics=MagicMock(),
    )
    entered = asyncio.Event()
    connection_context = MagicMock()

    async def wait_for_connection() -> object:
        entered.set()
        await asyncio.Event().wait()
        return object()

    connection_context.__aenter__ = AsyncMock(side_effect=wait_for_connection)
    connection_context.__aexit__ = AsyncMock(return_value=None)
    runtime.postgres = MagicMock(
        maintenance_connection=MagicMock(return_value=connection_context)
    )

    with patch("galadril_vision.streaming.app.AuthzOutboxFlusher"):
        startup = asyncio.create_task(runtime.start_background(MagicMock()))
        await entered.wait()
        startup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await startup

    assert runtime.authz_task is None


@pytest.mark.anyio
async def test_authz_startup_preserves_cancellation_on_cleanup_error() -> None:
    runtime = _Runtime(
        config=_config(),
        resources=(ResourceClass.CPU,),
        registry=MagicMock(configs=()),
        topics=MagicMock(),
        metrics=MagicMock(),
    )
    entered = asyncio.Event()

    async def open_connection() -> object:
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise OSError("fixture connection cleanup failed")

    connection_context = MagicMock()
    connection_context.__aenter__ = AsyncMock(side_effect=open_connection)
    runtime.postgres = MagicMock(
        maintenance_connection=MagicMock(return_value=connection_context)
    )

    with patch("galadril_vision.streaming.app.AuthzOutboxFlusher"):
        startup = asyncio.create_task(runtime.start_background(MagicMock()))
        await entered.wait()
        startup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await startup

    assert runtime.authz_task is None


def test_ray_connects_to_environment_cluster_without_local_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uses the KubeRay endpoint without starting local workers or dashboard."""
    initialize = MagicMock()
    ray_module = MagicMock(
        init=initialize, is_initialized=MagicMock(return_value=False)
    )
    monkeypatch.setenv("RAY_ADDRESS", "ray://vision-ray-head-svc:10001")

    with patch.dict(sys.modules, {"ray": ray_module}):
        started = _initialize_ray(_config())

    assert started is True
    initialize.assert_called_once_with(
        address="ray://vision-ray-head-svc:10001",
        namespace="galadril",
        ignore_reinit_error=True,
        log_to_driver=False,
    )


def test_empty_environment_uses_configured_cluster_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Treats an empty Compose variable as absent instead of disabling YAML."""
    initialize = MagicMock()
    ray_module = MagicMock(
        init=initialize, is_initialized=MagicMock(return_value=False)
    )
    config = _config()
    config.ray.address = "ray://configured-ray-head-svc:10001"
    monkeypatch.setenv("RAY_ADDRESS", "")

    with patch.dict(sys.modules, {"ray": ray_module}):
        started = _initialize_ray(config)

    assert started is True
    initialize.assert_called_once_with(
        address="ray://configured-ray-head-svc:10001",
        namespace="galadril",
        ignore_reinit_error=True,
        log_to_driver=False,
    )


def test_local_gpu_actor_uses_cpu_when_ray_detects_no_gpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps the single Compose worker runnable on CPU-only small systems."""
    ray_module = MagicMock(
        cluster_resources=MagicMock(return_value={"CPU": 4.0})
    )
    monkeypatch.delenv("RAY_ADDRESS", raising=False)

    with patch.dict(sys.modules, {"ray": ray_module}):
        requirement = _gpu_actor_requirement(_config())

    assert requirement == 0.0


def test_cluster_gpu_actor_requests_autoscalable_gpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Creates GPU resource demand when dispatching against KubeRay."""
    monkeypatch.setenv("RAY_ADDRESS", "ray://vision-ray-head-svc:10001")

    assert _gpu_actor_requirement(_config()) == 1.0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=prepend"]))


def test_embedded_ray_children_use_the_driver_dependency_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_vision.streaming.app import _inherit_ray_pythonpath

    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join(["/e2e/site-packages", "", "/bundle/site-packages"]),
    )
    monkeypatch.setattr(
        sys,
        "path",
        ["/bundle/site-packages", "/stdlib", "", "/bundle/site-packages"],
    )
    _inherit_ray_pythonpath()
    assert os.environ["PYTHONPATH"] == os.pathsep.join(
        ["/bundle/site-packages", "/stdlib", "/e2e/site-packages"]
    )


def test_embedded_ray_child_imports_configured_models_after_bundled_wheels(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Isolated drivers must retain deployment modules in child interpreters."""
    from galadril_vision.streaming.app import _inherit_ray_pythonpath

    bundle = tmp_path / "bundle"
    extension = tmp_path / "extension"
    bundle.mkdir()
    extension.mkdir()
    (bundle / "fixture_dependency.py").write_text('VERSION = "bundled"\n')
    (extension / "fixture_dependency.py").write_text('VERSION = "stale"\n')
    (extension / "fixture_model.py").write_text("NAME = 'configured_model'\n")
    monkeypatch.setattr(sys, "path", [str(bundle), *sys.path])
    monkeypatch.setenv("PYTHONPATH", str(extension))
    _inherit_ray_pythonpath()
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
