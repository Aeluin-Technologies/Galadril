"""Bounded concurrent qualification of released CPU inference results."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

import httpx
import psycopg
from assertions import require_mapping
from confluent_kafka import Consumer, TopicPartition
from confluent_kafka.admin import AdminClient
from empirical_data import RETAIL_LOAD_REQUESTS, RetailRow
from galadril_pipeline.events import EventStatus, StepResult
from pydantic import BaseModel, ValidationError

CPU_LOAD_CONCURRENCY = 24
CPU_LOAD_REQUESTS = RETAIL_LOAD_REQUESTS
_CPU_LOAD_SECONDS = 480.0
_BROKERS = "127.0.0.1:19092"
_COMMAND_TOPIC = "pipeline.commands.gpu.v1"


@dataclass(frozen=True, slots=True)
class ObservedResult:
    """One exact broker result and its observation time on the load runner."""

    result: StepResult
    observed_at: float


class CpuLoadResults:
    """Owns in-flight result correlation within one benchmark event loop."""

    def __init__(self, tenant: str, publication: str, capacity: int) -> None:
        self._tenant = tenant
        self._publication = publication
        self._capacity = capacity
        self._pending: dict[int, asyncio.Future[ObservedResult]] = {}
        self._commands: set[UUID] = set()
        self._events: set[UUID] = set()
        self.completed = 0
        self.peak_pending = 0

    def reserve(self, source_row: int) -> asyncio.Future[ObservedResult]:
        """Register a fixture row before its upload can publish an outcome."""
        if source_row in self._pending or len(self._pending) >= self._capacity:
            raise ValueError("CPU load exceeded its in-flight bound")
        future = asyncio.get_running_loop().create_future()
        self._pending[source_row] = future
        self.peak_pending = max(self.peak_pending, len(self._pending))
        return future

    def deliver(self, result: StepResult, observed_at: float) -> None:
        """Accept only a unique, successful result for an outstanding row."""
        if (
            result.tenant_id != self._tenant
            or result.pipeline != self._publication
            or result.step != "infer"
            or result.status is not EventStatus.COMPLETED
        ):
            raise ValueError(
                "CPU load received a foreign or failed inference result"
            )
        if (
            result.command_id in self._commands
            or result.event_id in self._events
        ):
            raise ValueError("Duplicate inference result in CPU load")

        data = require_mapping(result.output.get("data"), "inference data")
        prediction = require_mapping(data.get("prediction"), "prediction")
        evidence = require_mapping(
            prediction.get("scalar_evidence"), "retail row"
        )
        source_row = evidence.get("source_row")
        if type(source_row) is not int:
            raise ValueError("CPU load result has no exact fixture row")
        future = self._pending.pop(source_row, None)
        if future is None:
            raise ValueError("Unexpected inference input in CPU load")
        self._commands.add(result.command_id)
        self._events.add(result.event_id)
        self.completed += 1
        future.set_result(ObservedResult(result, observed_at))


async def observe_vision_results(
    deliver: Callable[[StepResult, float], None],
    is_complete: Callable[[], bool],
) -> None:
    """Observe the dedicated Kafka result partition with one consumer."""

    consumer = Consumer(
        {
            "bootstrap.servers": _BROKERS,
            "group.id": f"galadril-e2e-load-{uuid4()}",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "allow.auto.create.topics": False,
        }
    )
    try:
        consumer.assign([TopicPartition("pipeline.results.v1", 0, 0)])
        while not is_complete():
            message = consumer.poll(0)
            if message is None or message.error() is not None:
                await asyncio.sleep(0.01)
                continue
            payload = message.value()
            if not isinstance(payload, bytes):
                raise ValueError("CPU load received a malformed Kafka result")
            received_at = monotonic()
            try:
                result = StepResult.model_validate_json(payload)
            except ValidationError:
                raise ValueError(
                    "CPU load received a malformed Kafka result"
                ) from None
            deliver(result, received_at)
    finally:
        await asyncio.to_thread(consumer.close)


@dataclass(frozen=True, slots=True)
class CpuLoadObservation:
    """Verified latency and durable identity for an individual fixture input."""

    seconds: float
    started_at: float
    observed_at: float
    command_id: UUID
    event_id: UUID


class _CpuUsage(BaseModel):
    total_usage: int


class _Throttling(BaseModel):
    throttled_time: int


class _CpuStats(BaseModel):
    cpu_usage: _CpuUsage
    throttling_data: _Throttling | None = None


class _MemoryStats(BaseModel):
    usage: int


class _CgroupStats(BaseModel):
    cpu_stats: _CpuStats
    memory_stats: _MemoryStats


async def _stats(
    docker: httpx.AsyncClient, containers: tuple[str, ...]
) -> tuple[_CgroupStats, ...] | None:
    try:
        responses = await asyncio.gather(
            *(
                docker.get(
                    f"/containers/{container}/stats?stream=false&one-shot=true"
                )
                for container in containers
            )
        )
        for response in responses:
            response.raise_for_status()
        return tuple(
            _CgroupStats.model_validate_json(response.content)
            for response in responses
        )
    except (httpx.HTTPError, ValueError):
        return None


def _resource_report(
    samples: Sequence[tuple[_CgroupStats, ...]],
) -> dict[str, int | float | None]:
    if len(samples) < 2:
        return {
            "cpu_seconds": None,
            "peak_sampled_memory_bytes": None,
            "throttled_seconds": None,
        }
    first, *_, last = samples
    cpu_ns = sum(
        end.cpu_stats.cpu_usage.total_usage
        - start.cpu_stats.cpu_usage.total_usage
        for start, end in zip(first, last, strict=True)
    )
    throttled: list[int] = []
    for start, end in zip(first, last, strict=True):
        begin_throttle = start.cpu_stats.throttling_data
        end_throttle = end.cpu_stats.throttling_data
        if begin_throttle is not None and end_throttle is not None:
            throttled.append(
                end_throttle.throttled_time - begin_throttle.throttled_time
            )
    return {
        "cpu_seconds": cpu_ns / 1e9,
        "peak_sampled_memory_bytes": max(
            sum(container.memory_stats.usage for container in sample)
            for sample in samples
        ),
        "throttled_seconds": sum(throttled) / 1e9
        if len(throttled) == len(last)
        else None,
    }


@asynccontextmanager
async def sample_vision_cgroups(
    containers: tuple[str, ...],
) -> AsyncGenerator[Callable[[], dict[str, int | float | None]]]:
    """Sample the same complete Vision container set before, during and after."""
    stopped = asyncio.Event()
    samples: list[tuple[_CgroupStats, ...]] = []
    async with httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
        base_url="http://docker",
        timeout=3.0,
    ) as docker:

        async def sample_periodically() -> None:
            while not stopped.is_set():
                try:
                    await asyncio.wait_for(stopped.wait(), timeout=1.0)
                except TimeoutError:
                    sample = await _stats(docker, containers)
                    if sample is not None:
                        samples.append(sample)

        first = await _stats(docker, containers)
        if first is None:
            raise ValueError("Vision cgroup counters unavailable before load")
        samples.append(first)
        sampler = asyncio.create_task(sample_periodically())
        try:
            yield lambda: {
                **_resource_report(samples),
                "sample_count": len(samples),
            }
        finally:
            stopped.set()
            await sampler
        final = await _stats(docker, containers)
        if final is None:
            raise ValueError("Vision cgroup counters unavailable after load")
        samples.append(final)


async def _assert_durable_results(
    dsn: str,
    tenant: str,
    pipeline: str,
    observations: Sequence[CpuLoadObservation],
) -> None:
    expected = {
        (str(item.command_id), "completed", str(item.event_id))
        for item in observations
    }
    async with await psycopg.AsyncConnection.connect(
        dsn, connect_timeout=3
    ) as connection:
        cursor = await connection.execute(
            """SELECT command_id::text, status, result #>> '{event_id}'
               FROM pipeline_executions
               WHERE tenant_id = %s AND pipeline = %s AND step = 'infer' AND command_id::text = ANY(%s)""",
            (tenant, pipeline, [str(item.command_id) for item in observations]),
        )
        rows: Sequence[tuple[object, ...]] = await cursor.fetchall()
    assert len(rows) == len(expected)
    assert set(rows) == expected


def verify_topic_partitions(
    command_partitions: int, *, require_cpu_lane: bool = False
) -> None:
    """Require the expected command and isolated result partition counts."""
    admin = AdminClient(
        {"bootstrap.servers": _BROKERS, "allow.auto.create.topics": False}
    )
    metadata = admin.list_topics(timeout=5.0)
    command_topics = (_COMMAND_TOPIC,)
    if require_cpu_lane:
        command_topics += ("pipeline.commands.cpu.v1",)
    for topic in command_topics:
        command = metadata.topics.get(topic)
        if (
            command is None
            or command.error is not None
            or len(command.partitions) != command_partitions
        ):
            raise ValueError(
                "CPU load command topic does not have the requested partition count"
            )

    results = metadata.topics.get("pipeline.results.v1")
    if (
        results is None
        or results.error is not None
        or set(results.partitions) != {0}
    ):
        raise ValueError("CPU load requires a single isolated result partition")


async def exercise_cpu_load(
    rows: Sequence[RetailRow],
    *,
    mode: str,
    tenant: str,
    pipeline: str,
    dsn: str,
    containers: tuple[str, ...],
    execution_slots: int,
    command_partitions: int,
    upload: Callable[[RetailRow, int], Awaitable[str]],
    verify: Callable[[StepResult, RetailRow, str], None],
    report: Callable[[dict[str, object]], None],
) -> None:
    """Submit a closed workload above execution capacity and verify each release."""
    if len(rows) != CPU_LOAD_REQUESTS or len(
        {row.source_row for row in rows}
    ) != len(rows):
        raise ValueError(
            "CPU load requires the full set of distinct fixture rows"
        )
    await asyncio.to_thread(verify_topic_partitions, command_partitions)
    matcher = CpuLoadResults(tenant, pipeline, CPU_LOAD_CONCURRENCY)
    workload = iter(enumerate(rows))
    observations: list[CpuLoadObservation] = []
    promoted = 0
    samples: list[tuple[_CgroupStats, ...]] = []
    complete = asyncio.Event()
    durable_verified = False

    async def drive() -> None:
        nonlocal promoted
        for index, row in workload:
            started_at = monotonic()
            future = matcher.reserve(row.source_row)
            canonical_key = await upload(row, index)
            promoted += 1
            observed = await future
            verify(observed.result, row, canonical_key)
            observations.append(
                CpuLoadObservation(
                    observed.observed_at - started_at,
                    started_at,
                    observed.observed_at,
                    observed.result.command_id,
                    observed.result.event_id,
                )
            )

    async with httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
        base_url="http://docker",
        timeout=3.0,
    ) as docker:

        async def sample_resources() -> None:
            while not complete.is_set():
                sample = await _stats(docker, containers)
                if sample is not None:
                    samples.append(sample)
                try:
                    await asyncio.wait_for(complete.wait(), timeout=1.0)
                except TimeoutError:
                    continue

        initial = await _stats(docker, containers)
        if initial is not None:
            samples.append(initial)
        sampler = asyncio.create_task(sample_resources())
        try:
            async with asyncio.timeout(_CPU_LOAD_SECONDS):
                async with asyncio.TaskGroup() as group:
                    group.create_task(
                        observe_vision_results(
                            matcher.deliver,
                            lambda: matcher.completed == len(rows),
                        )
                    )
                    for _ in range(CPU_LOAD_CONCURRENCY):
                        group.create_task(drive())
            assert len(observations) == CPU_LOAD_REQUESTS
            await _assert_durable_results(dsn, tenant, pipeline, observations)
            durable_verified = True
        finally:
            complete.set()
            await sampler
            final = await _stats(docker, containers)
            if final is not None:
                samples.append(final)
            ordered = sorted(item.seconds for item in observations)
            count = len(ordered)
            wall = (
                max(item.observed_at for item in observations)
                - min(item.started_at for item in observations)
                if durable_verified
                else None
            )
            report(
                {
                    "schema_version": 1,
                    "mode": mode,
                    "workload": "retail_inference_closed_load_v1",
                    "fixture_model": "e2e_deterministic",
                    "cpu_only": True,
                    "includes_cold_inference": True,
                    "limits_per_role": {
                        "cpus": 3,
                        "memory_bytes": 4 * (1 << 30),
                    },
                    "execution_slots": execution_slots,
                    "command_partitions": command_partitions,
                    "client_concurrency": CPU_LOAD_CONCURRENCY,
                    "requested": CPU_LOAD_REQUESTS,
                    "promoted": promoted,
                    "kafka_results": matcher.completed,
                    "output_verified": count,
                    "durable_verified": durable_verified,
                    "peak_pending_results": matcher.peak_pending,
                    "makespan_seconds": wall,
                    "results_per_second": count / wall
                    if wall is not None and wall > 0
                    else None,
                    "p95_seconds": ordered[(95 * count + 99) // 100 - 1]
                    if durable_verified
                    else None,
                    "p99_seconds": ordered[(99 * count + 99) // 100 - 1]
                    if durable_verified
                    else None,
                    "vision_cgroups": _resource_report(samples),
                }
            )
