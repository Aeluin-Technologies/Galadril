"""Measures one immutable route on the Vision Python command application path."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import resource
import sys
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from typing import TypedDict

from galadril_ontology import GolBlockContract, GolRequest
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_vision.application.execution import (
    ExecutionRoute,
    PipelineExecutor,
)
from pydantic import JsonValue

_ROUTE = "benchmark/retail"
_SOURCE = "benchmark/raw/sales/row-1"
_ADMISSION = "benchmark-handle"
_RECEIPT: dict[str, JsonValue] = {"stored": True}


class LatencyReport(TypedDict):
    """Reports one timed phase using nearest-rank percentiles."""

    samples: int
    wall_ns: int
    process_cpu_ns: int
    operations_per_second: float
    p50_ns: int
    p95_ns: int
    p99_ns: int


class AdmissionReport(TypedDict):
    """Identifies the fixture and measures its three independent phases."""

    schema_version: int
    command_bytes: int
    python: str
    platform: str
    peak_rss_bytes: int
    cold_application_ns: int
    application: LatencyReport
    encode: LatencyReport
    decode: LatencyReport


class _Admission:
    def __init__(self, revision: str) -> None:
        self._revision = revision

    @asynccontextmanager
    async def bind(
        self,
        request: GolRequest,
        contract: GolBlockContract,
        *,
        admission: str | None,
    ) -> AsyncGenerator[None]:
        if (
            request.source_object_id != f"raw:{_SOURCE}"
            or request.pipeline_revision_id != self._revision
            or admission != _ADMISSION
        ):
            raise ValueError("Benchmark admission scope changed")
        yield


class _Sink:
    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        return _RECEIPT


def _command(revision: str) -> PipelineCommand:
    return PipelineCommand.model_validate(
        {
            "event_id": "00000000-0000-4000-8000-000000000001",
            "correlation_id": "00000000-0000-4000-8000-000000000002",
            "occurred_at": "2026-01-01T00:00:00Z",
            "tenant_id": "benchmark",
            "pipeline": f"{_ROUTE}/{revision}",
            "step": "store",
            "step_type": "sink",
            "resource_class": "cpu",
            "admission": _ADMISSION,
            "payload": {
                "record": {"storage_path": f"s3://lake/{_SOURCE}"},
                "embedding": [0.03125, -0.03125] * 512,
            },
        }
    )


def _executor(revision: str) -> PipelineExecutor:
    return PipelineExecutor(
        (
            ExecutionRoute(
                execution_id=f"{_ROUTE}/{revision}",
                tenant_id="benchmark",
                pipeline_id="retail",
                revision_id=revision,
                steps=(
                    PipelineStep.model_validate(
                        {
                            "step": "store",
                            "type": "sink",
                            "input_from": ["infer"],
                        }
                    ),
                ),
                handlers={"store": _Sink()},
            ),
        ),
        ontology_runtime=_Admission(revision),
    )


def summarize_latency(
    samples: Sequence[int], *, wall_ns: int, cpu_ns: int
) -> LatencyReport:
    """Calculates nearest-rank percentiles and measured throughput."""
    ordered = sorted(samples)
    count = len(ordered)
    if not count or wall_ns <= 0:
        raise ValueError(
            "Latency report requires samples and positive wall time"
        )

    def percentile(percent: int) -> int:
        return ordered[(count * percent + 99) // 100 - 1]

    return {
        "samples": count,
        "wall_ns": wall_ns,
        "process_cpu_ns": cpu_ns,
        "operations_per_second": count * 1_000_000_000 / wall_ns,
        "p50_ns": percentile(50),
        "p95_ns": percentile(95),
        "p99_ns": percentile(99),
    }


def _measure(operation: Callable[[], object], iterations: int) -> LatencyReport:
    timings: list[int] = []
    cpu_start = process_time_ns()
    wall_start = perf_counter_ns()
    for _ in range(iterations):
        started = perf_counter_ns()
        operation()
        timings.append(perf_counter_ns() - started)
    wall_ns = perf_counter_ns() - wall_start
    return summarize_latency(
        timings, wall_ns=wall_ns, cpu_ns=process_time_ns() - cpu_start
    )


async def run_benchmark(
    *,
    iterations: int,
    warmup: int,
    revision: str = "rev1",
    command_output: Path | None = None,
) -> AdmissionReport:
    """Measures warm application, encode and decode on one prebuilt command.

    A local admission fixture and mock sink preserve the production application
    boundary while holding external authorization, worker I/O and compute out
    of these timings. Cold timing starts at route construction.
    """
    if not 1 <= iterations <= 1_000_000 or not 0 <= warmup <= 1_000_000:
        raise ValueError(
            "Run requires 1–1,000,000 iterations and bounded warmup"
        )

    command = _command(revision)
    started = perf_counter_ns()
    executor = _executor(revision)
    result = await executor.process(command)
    cold_application_ns = perf_counter_ns() - started
    if result != _RECEIPT:
        raise RuntimeError("Benchmark sink receipt changed")

    def encode() -> bytes:
        return command.model_dump_json().encode("utf-8")

    encoded = encode()
    if command_output is not None:
        command_output.write_bytes(encoded)

    def decode() -> PipelineCommand:
        return PipelineCommand.model_validate_json(encoded)

    for _ in range(warmup):
        await executor.process(command)
        encode()
        decode()

    timings: list[int] = []
    cpu_start = process_time_ns()
    wall_start = perf_counter_ns()
    for _ in range(iterations):
        started = perf_counter_ns()
        await executor.process(command)
        timings.append(perf_counter_ns() - started)
    wall_ns = perf_counter_ns() - wall_start
    application = summarize_latency(
        timings, wall_ns=wall_ns, cpu_ns=process_time_ns() - cpu_start
    )
    encoding = _measure(encode, iterations)
    decoding = _measure(decode, iterations)

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "schema_version": 1,
        "command_bytes": len(encoded),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        "cold_application_ns": cold_application_ns,
        "application": application,
        "encode": encoding,
        "decode": decoding,
    }


class _Options(argparse.Namespace):
    iterations: int = 20_000
    warmup: int = 1_000
    revision: str = "rev1"
    command_output: Path | None = None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int)
    parser.add_argument("--warmup", type=int)
    parser.add_argument("--revision")
    parser.add_argument("--command-output", type=Path)
    options = _Options()
    parser.parse_args(namespace=options)
    print(
        json.dumps(
            asyncio.run(
                run_benchmark(
                    iterations=options.iterations,
                    warmup=options.warmup,
                    revision=options.revision,
                    command_output=options.command_output,
                )
            )
        )
    )
