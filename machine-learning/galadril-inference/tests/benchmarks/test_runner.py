"""Tests for reproducible model benchmark aggregation and comparison."""

from __future__ import annotations

import asyncio
import gc
from dataclasses import replace
from pathlib import Path

import pytest
from galadril_inference.benchmarks import (
    BenchmarkReport,
    compare_reports,
    run_benchmark,
)


def test_run_benchmark_excludes_warmup_and_calculates_percentiles() -> None:
    """Only measured calls should contribute to retained latency metrics."""
    calls = 0
    clock_values = iter(
        (0, 1_000_000, 2_000_000, 4_000_000, 5_000_000, 8_000_000)
    )

    def operation() -> None:
        nonlocal calls
        calls += 1

    report = run_benchmark(
        operation,
        model_name="test_model",
        model_version="1.0.0",
        backend="onnxruntime",
        warmup_iterations=2,
        measured_iterations=3,
        workload_seconds=2.0,
        clock_ns=lambda: next(clock_values),
    )

    assert calls == 5
    assert report.samples_ms == (1.0, 2.0, 3.0)
    assert report.summary.mean_ms == 2.0
    assert report.summary.p50_ms == 2.0
    assert report.summary.p95_ms == pytest.approx(2.9)
    assert report.summary.throughput_per_second == 500.0
    assert report.summary.real_time_factor == 0.001


def test_report_round_trip_preserves_samples(tmp_path: Path) -> None:
    """Persisted reports should retain exact samples and comparison metadata."""
    clock_values = iter((0, 2_000_000))
    report = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1.0.0",
        backend="onnxruntime",
        warmup_iterations=0,
        measured_iterations=1,
        metadata={"providers": ["CPUExecutionProvider"]},
        clock_ns=lambda: next(clock_values),
    )
    output = tmp_path / "report.json"

    report.write(output)
    restored = BenchmarkReport.read(output)

    assert restored == report


def test_compare_reports_calculates_candidate_speedup() -> None:
    """A lower candidate median should produce positive improvement metrics."""
    baseline_clock = iter((0, 4_000_000, 5_000_000, 9_000_000))
    candidate_clock = iter((0, 2_000_000, 3_000_000, 5_000_000))
    baseline = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1.0.0",
        backend="pytorch",
        warmup_iterations=0,
        measured_iterations=2,
        clock_ns=lambda: next(baseline_clock),
    )
    candidate = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1.1.0",
        backend="onnxruntime",
        warmup_iterations=0,
        measured_iterations=2,
        clock_ns=lambda: next(candidate_clock),
    )

    comparison = compare_reports(baseline, candidate)

    assert comparison.speedup == 2.0
    assert comparison.latency_improvement_pct == 50.0
    assert comparison.throughput_improvement_pct == 100.0


def test_run_benchmark_rejects_invalid_iterations() -> None:
    """Invalid benchmark sizes should fail before invoking the model."""
    with pytest.raises(ValueError, match="measured_iterations"):
        run_benchmark(
            lambda: None,
            model_name="test_model",
            model_version="1.0.0",
            backend="onnxruntime",
            measured_iterations=0,
        )


def test_compare_reports_rejects_different_workloads() -> None:
    """Reports with different devices or inputs must not imply a valid speedup."""
    baseline_clock = iter((0, 2_000_000))
    candidate_clock = iter((0, 1_000_000))
    baseline = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1.0.0",
        backend="pytorch",
        warmup_iterations=0,
        measured_iterations=1,
        metadata={"device_request": "cpu"},
        clock_ns=lambda: next(baseline_clock),
    )
    candidate = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1.1.0",
        backend="onnxruntime",
        warmup_iterations=0,
        measured_iterations=1,
        metadata={"device_request": "cuda"},
        clock_ns=lambda: next(candidate_clock),
    )

    with pytest.raises(ValueError, match="device_request"):
        compare_reports(baseline, candidate)


@pytest.mark.parametrize("duration", [float("nan"), float("inf")])
def test_rejects_nonfinite_workload_before_running_model(
    duration: float,
) -> None:
    def operation() -> None:
        raise AssertionError(
            "Invalid benchmark metadata must fail before inference"
        )

    with pytest.raises(ValueError, match="workload_seconds"):
        run_benchmark(
            operation,
            model_name="test_model",
            model_version="1",
            backend="onnxruntime",
            workload_seconds=duration,
        )


def test_rejects_clock_with_no_measurable_elapsed_time() -> None:
    with pytest.raises(ValueError, match="measurable elapsed time"):
        run_benchmark(
            lambda: None,
            model_name="test_model",
            model_version="1",
            backend="onnxruntime",
            warmup_iterations=0,
            measured_iterations=1,
            clock_ns=lambda: 0,
        )


def test_cancelled_operation_restores_previous_gc_state() -> None:
    previous_gc = gc.isenabled()
    gc.disable()

    def cancelled_operation() -> None:
        gc.enable()
        raise asyncio.CancelledError

    try:
        with pytest.raises(asyncio.CancelledError):
            run_benchmark(
                cancelled_operation,
                model_name="test_model",
                model_version="1",
                backend="onnxruntime",
                warmup_iterations=0,
                measured_iterations=1,
            )
        assert not gc.isenabled()
    finally:
        if previous_gc:
            gc.enable()
        else:
            gc.disable()


@pytest.mark.parametrize("corrupted_count", ["true", "3"])
def test_report_rejects_invalid_recorded_sample_counts(
    tmp_path: Path, corrupted_count: str
) -> None:
    clock_values = iter((0, 2_000_000))
    report = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1",
        backend="onnxruntime",
        warmup_iterations=0,
        measured_iterations=1,
        clock_ns=lambda: next(clock_values),
    )
    output = tmp_path / "report.json"
    output.write_text(
        report.to_json().replace(
            '"measured_iterations": 1',
            f'"measured_iterations": {corrupted_count}',
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="measured_iterations"):
        BenchmarkReport.read(output)


@pytest.mark.parametrize("throughput", [0.0, float("inf")])
def test_comparison_requires_finite_positive_throughput(
    throughput: float,
) -> None:
    clock_values = iter((0, 2_000_000))
    good = run_benchmark(
        lambda: None,
        model_name="test_model",
        model_version="1",
        backend="onnxruntime",
        warmup_iterations=0,
        measured_iterations=1,
        clock_ns=lambda: next(clock_values),
    )
    bad = replace(
        good, summary=replace(good.summary, throughput_per_second=throughput)
    )

    with pytest.raises(ValueError, match="throughput"):
        compare_reports(bad, good)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
