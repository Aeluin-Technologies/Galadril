"""Verifies CPU causal-window parity through the pinned Ray Data runtime."""

from __future__ import annotations

import os
import sys
from collections import Counter
from importlib import import_module
from random import Random
from typing import Protocol, runtime_checkable
from uuid import uuid4

import pytest
from pcmci_windows import (
    CausalWindow,
    Signal,
    analyze_window,
    stream_causal_windows,
)


@runtime_checkable
class _RayRuntime(Protocol):
    def init(
        self, *, address: str, num_cpus: int, include_dashboard: bool
    ) -> object: ...

    def shutdown(self) -> None: ...


def _window(window_id: str, lag: int, seed: int) -> CausalWindow:
    """Builds one ordered series with a known lag using the Amarth test shape."""
    generator = Random(seed)
    cause = [generator.gauss(0, 1) for _ in range(600)]
    noise = [generator.gauss(0, 0.05) for _ in range(600)]
    effect = noise[:lag] + [
        offset + 0.95 * signal
        for offset, signal in zip(noise[lag:], cause[:-lag], strict=True)
    ]
    return CausalWindow(
        window_id=window_id,
        signals=[
            Signal(name="cause", samples=cause),
            Signal(name="effect", samples=effect),
        ],
    )


def test_ray_data_preserves_scientific_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    monkeypatch.setenv("RAY_AUTH_MODE", "token")
    monkeypatch.setenv("RAY_AUTH_TOKEN", str(uuid4()))
    monkeypatch.setenv("RAY_USAGE_STATS_ENABLED", "0")
    monkeypatch.setenv("RAY_ENABLE_UV_RUN_RUNTIME_ENV", "0")
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")
    monkeypatch.setenv("OMP_NUM_THREADS", "1")

    expected_lags = {"first": 1, "second": 3, "third": 5, "fourth": 2}
    windows = [
        _window(window_id, lag, seed)
        for seed, (window_id, lag) in enumerate(expected_lags.items(), start=42)
    ]
    generator = Random(231)
    no_edge_window = CausalWindow(
        window_id="independent",
        signals=[
            Signal(
                name=name,
                samples=[generator.gauss(0, 1) for _ in range(600)],
            )
            for name in ("left", "right")
        ],
    )
    windows.insert(0, no_edge_window)

    expected = {window.window_id: analyze_window(window) for window in windows}
    assert expected[no_edge_window.window_id].edges == []
    for window_id, lag in expected_lags.items():
        result = expected[window_id]
        assert {(edge.source, edge.target): edge.lag for edge in result.edges}[
            ("cause", "effect")
        ] == lag

    runtime = import_module("ray")
    if not isinstance(runtime, _RayRuntime):
        raise TypeError("Missing public Ray cluster API")

    runtime.init(address="local", num_cpus=2, include_dashboard=False)
    try:
        actual = list(stream_causal_windows(windows, parallelism=2))
    finally:
        runtime.shutdown()

    assert Counter(result.window_id for result in actual) == Counter(
        expected.keys()
    )
    assert {result.window_id: result for result in actual} == expected


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
