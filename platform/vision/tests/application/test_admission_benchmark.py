"""Checks the CPU benchmark scope and nearest-rank latency calculation."""

import asyncio
import sys

import pytest
from admission_benchmark import run_benchmark, summarize_latency


def test_latency_uses_nearest_rank_on_unsorted_samples() -> None:
    report = summarize_latency(
        [100, *range(1, 100)], wall_ns=10_000, cpu_ns=500
    )

    assert report["samples"] == 100
    assert report["p50_ns"] == 50
    assert report["p95_ns"] == 95
    assert report["p99_ns"] == 99
    assert report["operations_per_second"] == 10_000_000


def test_benchmark_measures_admission_and_serialization_separately() -> None:
    report = asyncio.run(run_benchmark(iterations=10, warmup=2))

    assert report["command_bytes"] > 0
    for phase in ("application", "encode", "decode"):
        assert report[phase]["samples"] == 10
        assert report[phase]["p99_ns"] >= report[phase]["p50_ns"] > 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
