"""Measure the authorized CPU SigLIP2 pipeline through its real durable sink."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic

import psycopg
from assertions import eventually, require_mapping, require_sequence
from clients import (
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    canonical_spicedb_object_id,
)
from empirical_data import (
    RETAIL_LOAD_SHA256,
    RETAIL_LOAD_STOCK,
    RETAIL_SOURCE_SHA256,
    RetailRow,
)
from galadril_pipeline.events import Failure, StepResult
from gateway_scenario import GatewayScenario
from pydantic import TypeAdapter, ValidationError
from vision_command_load import CorrelatedPipelineResults, PipelineObservation
from vision_cpu_fixture import VisionCpuConfiguration
from vision_cpu_load import (
    CPU_LOAD_CONCURRENCY,
    observe_vision_results,
    sample_vision_cgroups,
    verify_topic_partitions,
)
from vision_kafka_input import (
    MODEL_DIMENSIONS,
    MODEL_VERSION,
    SCIENTIFIC_MODEL_NAME,
    KafkaInputFixture,
    PreparedKafkaInput,
)

_PREPARE_TIMEOUT_SECONDS = 120.0
_LOAD_TIMEOUT_SECONDS = 480.0
_STATE_ROW = TypeAdapter(tuple[str, str, str, str, str])


@dataclass(frozen=True, slots=True)
class _Sample:
    source_key: str
    receipt: PipelineObservation
    embedding: tuple[float, ...]
    sent_at: float

    def storage_identity(self) -> tuple[str, str]:
        record = require_mapping(
            self.receipt.sink.output.get("record"), "sink record"
        )
        record_id = record.get("record_id")
        (resolved,) = require_sequence(
            self.receipt.resolution.output.get("data"), "resolution"
        )
        entity = require_mapping(resolved, "resolved entity").get(
            "resolved_entity_id"
        )
        if (
            not isinstance(record_id, str)
            or not record_id
            or not isinstance(entity, str)
            or not entity
        ):
            raise ValueError("Vision did not bind the persisted state identity")

        scope = hashlib.sha256(f"raw:{self.source_key}".encode()).hexdigest()
        local = hashlib.sha256(f"evt_{record_id}".encode()).hexdigest()
        return f"gol:{scope}:{local}", entity


async def _outbox_empty() -> bool:
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, connect_timeout=3
    ) as connection:
        cursor = await connection.execute(
            "SELECT NOT EXISTS(SELECT 1 FROM authz_outbox WHERE tenant_id = %s)",
            (TENANT_ID,),
        )
        return await cursor.fetchone() == (True,)


async def _verify_storage(
    pipeline: str,
    samples: Sequence[_Sample],
    assert_vector: Callable[
        [Sequence[tuple[object, ...]], tuple[float, ...]], None
    ],
) -> None:
    expected_ledger = {
        (
            result.step,
            str(result.command_id),
            "completed",
            str(result.event_id),
            str(result.correlation_id),
        )
        for sample in samples
        for result in (
            sample.receipt.inference,
            sample.receipt.resolution,
            sample.receipt.sink,
        )
    }
    assert len(expected_ledger) == 3 * len(samples)
    expected_states = {
        sample.storage_identity(): sample.embedding for sample in samples
    }
    assert len(expected_states) == len(samples)

    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, connect_timeout=3
    ) as connection:
        ledger = await connection.execute(
            """SELECT step, command_id::text, status, result->>'event_id', correlation_id::text
               FROM pipeline_executions WHERE tenant_id = %s AND pipeline = %s""",
            (TENANT_ID, pipeline),
        )
        entries: Sequence[tuple[object, ...]] = await ledger.fetchall()
        assert (
            len(entries) == len(expected_ledger)
            and set(entries) == expected_ledger
        )

        states = await connection.execute(
            """SELECT state.event_id, state.entity_id, embedding.embedding::text,
                      embedding.metadata->>'model_name', embedding.metadata->>'model_version'
               FROM entity_states AS state
               JOIN entity_embeddings AS embedding
                 ON embedding.tenant_id = state.tenant_id
                AND embedding.entity_id = state.entity_id
                AND embedding.metadata->>'event_id' = state.event_id
               WHERE state.tenant_id = %s AND state.state_type = 'E2E_OBSERVATION'""",
            (TENANT_ID,),
        )
        rows: Sequence[tuple[object, ...]] = await states.fetchall()
    assert len(rows) == len(expected_states)
    for row in rows:
        event_id, entity_id, vector, name, version = _STATE_ROW.validate_python(
            row, strict=True
        )
        assert_vector(
            [(vector, name, version)],
            expected_states.pop((event_id, entity_id)),
        )
    assert not expected_states


async def _verify_authorizations(
    scenario: GatewayScenario, samples: Sequence[_Sample]
) -> None:
    sources = await scenario.spicedb.event_sources()
    checked: dict[str, frozenset[str]] = {}
    for sample in samples:
        event, entity = sample.storage_identity()
        expected_source = canonical_spicedb_object_id(sample.source_key)
        assert (
            sources.get(canonical_spicedb_object_id(f"{TENANT_ID}/{event}"))
            == expected_source
        )
        if entity not in checked:
            checked[entity] = await scenario.spicedb.entity_source_raw_ids(
                entity
            )
            scope = f"{TENANT_ID}/{entity}"
            for user, expected in ((UPLOADER_ID, True), (OUTSIDER_ID, False)):
                assert (
                    await scenario.spicedb.allowed(
                        resource_type="entity_state",
                        resource_id=scope,
                        permission="view",
                        user_id=user,
                    )
                    is expected
                )
        assert expected_source in checked[entity]


async def _watch_failures(pipeline: str) -> None:
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN,
        connect_timeout=3,
        autocommit=True,
        options="-c statement_timeout=3000",
    ) as connection:
        while True:
            await asyncio.sleep(1.0)
            cursor = await connection.execute(
                """SELECT step, error FROM pipeline_executions
                   WHERE tenant_id = %s AND pipeline = %s AND status = 'failed'
                     AND NOT retry_pending LIMIT 1""",
                (TENANT_ID, pipeline),
            )
            row: tuple[object, ...] | None = await cursor.fetchone()
            if row is not None:
                step, error = row
                if step not in ("infer", "resolve", "sink"):
                    raise RuntimeError(
                        "Vision durable load failed at an unknown stage"
                    )
                if isinstance(error, str) and len(error) <= 512:
                    try:
                        failure = Failure.model_validate_json(error)
                    except ValidationError:
                        pass
                    else:
                        raise RuntimeError(
                            f"Vision {step} durable failure ({failure.phase.value}/{failure.code.value})"
                        )
                raise RuntimeError(f"Vision {step} durable failure")


async def _prepare_inputs(
    fixture: KafkaInputFixture, rows: Sequence[RetailRow]
) -> tuple[PreparedKafkaInput, ...]:
    work = iter(enumerate(rows))
    prepared: dict[int, PreparedKafkaInput] = {}

    async def stage_sources() -> None:
        for index, row in work:
            prepared[index] = await fixture.prepare(index, row)

    async with (
        asyncio.timeout(_PREPARE_TIMEOUT_SECONDS),
        asyncio.TaskGroup() as taskgroup,
    ):
        for _ in range(CPU_LOAD_CONCURRENCY):
            taskgroup.create_task(stage_sources())
    return tuple(prepared[index] for index in range(len(rows)))


async def run_rust_local_load(
    scenario: GatewayScenario,
    settings: VisionCpuConfiguration,
    fixture: KafkaInputFixture,
    pipeline: str,
    rows: Sequence[RetailRow],
    *,
    check_embedding: Callable[[StepResult, str], tuple[float, ...]],
    assert_vector: Callable[
        [Sequence[tuple[object, ...]], tuple[float, ...]], None
    ],
) -> dict[str, object]:
    """Collect and verify one cold, closed workload with three durable stages."""
    await asyncio.to_thread(
        verify_topic_partitions,
        settings.command_partitions,
        require_cpu_lane=True,
    )
    inputs = await _prepare_inputs(fixture, rows)
    work = iter(zip(rows, inputs, strict=True))
    results = CorrelatedPipelineResults(
        TENANT_ID, pipeline, capacity=CPU_LOAD_CONCURRENCY
    )
    observations: list[_Sample] = []
    roles = (*settings.services, "vision-authz-relay")
    containers = await scenario.environment.cpu_vision_container_ids(roles)
    assert len(containers) == len(set(containers)) == len(roles) == 4

    async def drive() -> None:
        for row, prepared in work:
            receipt = results.reserve(prepared.source_key)
            sent_at = monotonic()
            assert await fixture.send(prepared) == prepared.source_key
            observed = await receipt
            embedding = check_embedding(observed.inference, row.stock_code)
            assert observed.sink.output.get("data") == {"persisted": True}
            observations.append(
                _Sample(prepared.source_key, observed, embedding, sent_at)
            )

    async with sample_vision_cgroups(containers) as cgroup:
        window_start = monotonic()
        async with (
            asyncio.timeout(_LOAD_TIMEOUT_SECONDS),
            asyncio.TaskGroup() as taskgroup,
        ):
            collector = taskgroup.create_task(
                observe_vision_results(
                    results.deliver, lambda: results.completed == len(rows)
                )
            )
            failure_watcher = taskgroup.create_task(_watch_failures(pipeline))
            for _ in range(CPU_LOAD_CONCURRENCY):
                taskgroup.create_task(drive())
            try:
                await collector
                await eventually(
                    _outbox_empty,
                    timeout_seconds=30.0,
                    description="tenant authorization outbox drain",
                )
            finally:
                failure_watcher.cancel()
        sampled_seconds = monotonic() - window_start

    assert len(observations) == len(rows) == results.completed
    assert results.peak_pending == CPU_LOAD_CONCURRENCY
    await _verify_storage(pipeline, observations, assert_vector)
    await _verify_authorizations(scenario, observations)
    await scenario.environment.assert_cpu_vision_stable(settings)
    assert (
        await scenario.environment.cpu_vision_container_ids(roles) == containers
    )

    resource_usage = cgroup()
    usage_seconds = resource_usage["cpu_seconds"]
    peak_memory = resource_usage["peak_sampled_memory_bytes"]
    assert usage_seconds is not None and usage_seconds > 0
    assert peak_memory is not None and peak_memory > 0
    delays = sorted(
        item.receipt.observed_at - item.sent_at for item in observations
    )
    last_sink = max(item.receipt.observed_at for item in observations)
    first_send = min(item.sent_at for item in observations)
    makespan = last_sink - first_send
    assert makespan > 0 and delays[0] >= 0
    return {
        "schema_version": 1,
        "mode": "rust-local",
        "model": SCIENTIFIC_MODEL_NAME,
        "model_version": MODEL_VERSION,
        "dimensions": MODEL_DIMENSIONS,
        "device": "cpu",
        "quantization": "int8",
        "workload": "retail_single_sku_gateway_kafka_infer_resolve_sink",
        "cohort": {
            "stock": RETAIL_LOAD_STOCK,
            "source_archive_sha256": RETAIL_SOURCE_SHA256,
            "fixture_sha256": RETAIL_LOAD_SHA256,
        },
        "cold_model": True,
        "requests": len(observations),
        "client_concurrency": CPU_LOAD_CONCURRENCY,
        "execution_slots": settings.execution_slots,
        "command_partitions": settings.command_partitions,
        "peak_pending_results": results.peak_pending,
        "latency_window": "before Kafka send to receipt of the final durable-stage result",
        "latency_percentiles": "nearest_rank",
        "makespan_seconds": makespan,
        "time_to_first_result_seconds": min(
            item.receipt.observed_at for item in observations
        )
        - first_send,
        "results_per_second": len(observations) / makespan,
        "p50_seconds": delays[(50 * len(delays) + 99) // 100 - 1],
        "p95_seconds": delays[(95 * len(delays) + 99) // 100 - 1],
        "p99_seconds": delays[(99 * len(delays) + 99) // 100 - 1],
        "storage_and_authorization_verified": len(observations),
        "durable_execution_rows_verified": 3 * len(observations),
        "authorization_outbox_empty": True,
        "cgroup_window": "before Kafka send to tenant authorization outbox drain",
        "cgroup_services": roles,
        "cgroup_excludes": ("gateway", "postgres", "redpanda", "spicedb"),
        "cgroup_memory_target_sample_interval_seconds": 1.0,
        "cgroup_memory_metric": "docker_memory_stats_usage_including_cache",
        "authz_relay_limit": "docker_daemon_default",
        "cgroup_window_seconds": sampled_seconds,
        "vision_role_limits": {
            role: {"cpus": cpus, "memory_bytes": memory}
            for role in settings.services
            for cpus, memory in (settings.limits(role),)
        },
        "vision_cgroups": resource_usage,
    }
