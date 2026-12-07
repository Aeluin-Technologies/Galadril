"""Read-only CPU qualification through the real Galadril lifecycle stack."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from time import monotonic
from typing import Literal

import psycopg
import pytest
from assertions import (
    complete_tempo_trace,
    eventually,
    require_mapping,
    tempo_spans,
)
from clients import (
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    consume_cpu_result,
    consume_lineage,
    read_tempo_trace,
    vision_runtime_ready,
)
from empirical_data import RetailRow, load_retail_rows
from environment import runfile
from galadril_pipeline.events import EventStatus, StepResult
from galadril_pipeline.telemetry_contract import SPAN_VISION_STEP_EXECUTE
from gateway_scenario import GatewayScenario, gateway_scenario
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import publish_fixture_pipeline
from psycopg import sql
from vision_cpu_fixture import (
    VISION_CPU_GROUPS,
    RayJournalFixture,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)
from vision_cpu_load import (
    CPU_LOAD_CONCURRENCY,
    CPU_LOAD_REQUESTS,
    exercise_cpu_load,
)

pytestmark = pytest.mark.anyio
_WARMUP = 4
_MEASURED = 32


async def _prepare_ray_database(journal: RayJournalFixture) -> None:
    schema = runfile(
        "platform/vision/rust/sql/ray_runtime_journal.sql"
    ).read_bytes()
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, autocommit=True
    ) as host:
        await host.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(journal.owner), sql.Literal(journal.password)
            )
        )
        await host.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(journal.database), sql.Identifier(journal.owner)
            )
        )
        await host.execute(
            sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(journal.database)
            )
        )

    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN,
        user=journal.owner,
        password=journal.password,
        dbname=journal.database,
    ) as owner:
        await owner.execute(schema, prepare=False)


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asyncio backend."""
    return "asyncio"


def _assert_model_output(result: StepResult, row: RetailRow, key: str) -> None:
    assert result.status is EventStatus.COMPLETED
    record = require_mapping(result.output.get("record"), "source")
    assert record.get("storage_path") == f"s3://lake/{key}"
    data = require_mapping(result.output.get("data"), "inference data")
    assert data.get("model_name") == "e2e_deterministic"
    prediction = require_mapping(data.get("prediction"), "prediction")
    assert prediction.get("label") == "retail-customer"
    assert prediction.get("scalar_evidence") == {"source_row": row.source_row}
    bits = hashlib.shake_256(str(row.customer_id).encode("ascii")).digest(1024)
    assert prediction.get("embedding") == [
        (1.0 if bit & 1 else -1.0) / 32.0 for bit in bits
    ]


async def _assert_durable_result(result: StepResult) -> None:
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN, connect_timeout=3
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT status, result #>> '{event_id}'
            FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline = %s AND command_id = %s AND step = 'infer'
            """,
            (TENANT_ID, result.pipeline, result.command_id),
        )
        rows: Sequence[tuple[object, ...]] = await cursor.fetchall()
    assert rows == [("completed", str(result.event_id))]


async def _sample(
    scenario: GatewayScenario,
    row: RetailRow,
    index: int,
    offset: int,
    pipeline: str,
) -> tuple[int, StepResult, float]:
    content = json.dumps(
        {"customer_id": row.customer_id, "source_row": row.source_row}
    ).encode("ascii")
    started = monotonic()
    key = await upload_fixture_text(
        scenario, content, f"e2e-record-{index:02}.txt"
    )
    next_offset, result = await consume_cpu_result(offset, pipeline, key)
    elapsed = monotonic() - started

    _assert_model_output(result, row, key)
    await _assert_durable_result(result)
    return next_offset, result, elapsed


async def _trace_seconds(mode: VisionCpuMode, result: StepResult) -> float:
    lineage = await consume_lineage(
        {"infer": frozenset({"accepted", "running", "completed"})},
        str(result.correlation_id),
        60.0,
    )
    trace_ids: set[str] = set()
    for event in lineage:
        candidate = event.get("trace_id")
        if isinstance(candidate, str):
            trace_ids.add(candidate)
    (trace_id,) = trace_ids
    span_name = (
        SPAN_VISION_STEP_EXECUTE
        if mode is VisionCpuMode.PYTHON
        else "vision.command.handle"
    )
    services = frozenset({"galadril-intake", "galadril-vision"})

    async def sample_span() -> Mapping[str, object] | None:
        trace = complete_tempo_trace(await read_tempo_trace(trace_id), services)
        if trace is None:
            return None
        spans = [
            span for span in tempo_spans(trace) if span.get("name") == span_name
        ]
        if not spans:
            return None
        (span,) = spans
        return span

    span = await eventually(
        sample_span,
        timeout_seconds=90.0,
        description="correlated CPU Vision span",
    )
    started = span.get("startTimeUnixNano")
    ended = span.get("endTimeUnixNano")
    assert isinstance(started, str) and isinstance(ended, str)
    duration = int(ended) - int(started)
    assert duration > 0
    return duration / 1_000_000_000


async def test_cpu_vision_published_inference() -> None:
    """Verify equivalent released results on each selected Vision engine."""
    mode = VisionCpuMode(os.environ["GALADRIL_E2E_VISION_CPU_MODE"])
    load = os.environ.get("GALADRIL_E2E_VISION_CPU_LOAD") == "1"
    slots: Literal[1, 2] = (
        2 if os.environ.get("GALADRIL_E2E_VISION_NATIVE_SLOTS") == "2" else 1
    )
    count = CPU_LOAD_REQUESTS if load else 1 + _WARMUP + _MEASURED
    rows = load_retail_rows()[:count]
    assert len(rows) == count
    if load:
        print(
            f"Vision CPU load: {mode.value}, {count} requests, "
            f"{CPU_LOAD_CONCURRENCY} concurrent clients, {slots} execution slots",
            flush=True,
        )

    async with gateway_scenario() as scenario:
        publication = await publish_fixture_pipeline(
            scenario, dict(cpu_pipeline_fixture(TENANT_ID, PIPELINE_ID))
        )
        settings = vision_cpu_configuration(
            mode,
            TENANT_ID,
            PIPELINE_ID,
            publication.revision,
            execution_slots=slots,
        )
        if settings.ray_journal is not None:
            await _prepare_ray_database(settings.ray_journal)
        started = await scenario.environment.start_cpu_vision(settings)
        await eventually(
            lambda: vision_runtime_ready(VISION_CPU_GROUPS),
            timeout_seconds=300.0,
            description="CPU Vision ingress and inference consumers",
        )
        startup_seconds = monotonic() - started
        pipeline = f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}"
        if load:

            async def upload(row: RetailRow, index: int) -> str:
                content = json.dumps(
                    {
                        "customer_id": row.customer_id,
                        "source_row": row.source_row,
                    }
                ).encode("ascii")
                return await upload_fixture_text(
                    scenario, content, f"e2e-record-{index % 100:02}.txt"
                )

            def report_load(sample: dict[str, object]) -> None:
                sample["startup_seconds"] = startup_seconds
                body = json.dumps(sample, sort_keys=True)
                print(f"Vision CPU load qualification: {body}", flush=True)
                if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
                    (Path(output) / "vision-cpu-load.json").write_text(
                        body + "\n", encoding="utf-8"
                    )

            await exercise_cpu_load(
                rows,
                mode=mode.value,
                tenant=TENANT_ID,
                pipeline=pipeline,
                dsn=POSTGRES_DSN,
                containers=await scenario.environment.cpu_vision_container_ids(),
                execution_slots=settings.execution_slots,
                command_partitions=settings.command_partitions,
                upload=upload,
                verify=_assert_model_output,
                report=report_load,
            )
            await scenario.environment.assert_cpu_vision_stable()
            return

        offset, cold_result, cold_seconds = await _sample(
            scenario, rows[0], 0, 0, pipeline
        )

        latencies: list[float] = []
        result = cold_result
        for index, row in enumerate(rows[1:], start=1):
            offset, result, elapsed = await _sample(
                scenario, row, index, offset, pipeline
            )
            if index > _WARMUP:
                latencies.append(elapsed)

        trace_seconds = await _trace_seconds(mode, result)
        await scenario.environment.assert_cpu_vision_stable()

    ordered = sorted(latencies)
    count = len(ordered)
    assert count == _MEASURED
    report = json.dumps(
        {
            "schema_version": 1,
            "mode": mode.value,
            "cpu_only": True,
            "workload": "retail_inference_v1",
            "limits_per_role": {"cpus": 3, "memory_bytes": 4 * (1 << 30)},
            "sample_count": count,
            "warmup_count": _WARMUP,
            "startup_seconds": startup_seconds,
            "first_result_seconds": cold_seconds,
            "warm_result_p50_seconds": ordered[(50 * count + 99) // 100 - 1],
            "warm_result_p95_seconds": ordered[(95 * count + 99) // 100 - 1],
            "warm_result_p99_seconds": ordered[(99 * count + 99) // 100 - 1],
            "warm_serial_results_per_second": count / sum(latencies),
            "last_vision_span_seconds": trace_seconds,
        },
        sort_keys=True,
    )
    print(f"Vision CPU qualification: {report}", flush=True)
    if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
        (Path(output) / "vision-cpu-qualification.json").write_text(
            report + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
