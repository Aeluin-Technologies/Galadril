"""Run independent, bounded scenario jobs on separate real Ray actors."""

from __future__ import annotations

import os
import sys
from importlib import import_module
from threading import Event
from typing import Protocol, runtime_checkable
from uuid import uuid4

import pytest
from amarth.scenario_contract import Result
from galadril_inference.models.statistics import RobustLocation
from galadril_inference.partition.contracts import Plan, Snapshot
from galadril_inference.partition.execution import Job, execute
from galadril_vision.adapters.scenarios import run_scenario


class _Worker:
    """Hold the numerical estimator inside the same actor across experiments."""

    def __init__(self) -> None:
        self.model = RobustLocation()

    def run(self, level: int) -> tuple[int, str]:
        plan = Plan.model_validate(
            {
                "features": ["reading"],
                "axes": [{"field": "region", "kind": "category"}],
                "version": "1.0.0",
            }
        )
        evidence = Snapshot.model_validate(
            [{"reading": v, "region": str(v % 2)} for v in range(16)]
        )
        scenario = {
            "version": 1,
            "levels": [level],
            "seed": 11,
            "replications": 64,
            "workers": 2,
            "variables": [
                {"name": "base", "metric": "location"},
                {
                    "name": "offset",
                    "value": 0,
                    "min": 0,
                    "max": 5,
                    "mutable": True,
                },
                {"name": "observed", "value": 0},
            ],
            "stages": [
                {
                    "id": "shift",
                    "method": "linear",
                    "version": "1",
                    "inputs": {"x": "base", "shift": "offset"},
                    "outputs": {"result": "observed"},
                    "options": {"weights": {"x": 1, "shift": 1}, "noise": 0.1},
                }
            ],
            "observe": ["observed"],
            "optimization": {
                "version": 1,
                "validation": 64,
                "decisions": [
                    {"name": "shift", "variable": "offset", "values": [0, 1, 2]}
                ],
                "objectives": [
                    {
                        "name": "signal",
                        "measure": {"metric": "observed", "level": level},
                        "direction": "max",
                    }
                ],
            },
            "variants": [
                {
                    "name": "test",
                    "changes": [{"variable": "offset", "value": 2}],
                }
            ],
        }
        report = execute(self.model, plan, evidence)
        result = run_scenario(
            scenario,
            None,
            None,
            self.model,
            Job(plan, evidence),
            report,
            ("qualification", str(level)),
            Event(),
        )
        return os.getpid(), result.model_dump_json()


class _Task(Protocol):
    def remote(self, level: int) -> object: ...


class _Actor(Protocol):
    @property
    def run(self) -> _Task: ...


class _Factory(Protocol):
    def remote(self) -> _Actor: ...


@runtime_checkable
class _Runtime(Protocol):
    def init(
        self, *, address: str, num_cpus: int, include_dashboard: bool
    ) -> object: ...
    def remote(self, cls: type[_Worker], /) -> _Factory: ...
    def get(
        self, futures: list[object], /, *, timeout: int
    ) -> list[tuple[int, str]]: ...
    def shutdown(self) -> None: ...


def test_real_actors_match_serial_at_each_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in {
        "PYTHONPATH": os.pathsep.join(sys.path),
        "RAY_AUTH_MODE": "token",
        "RAY_AUTH_TOKEN": str(uuid4()),
        "RAY_USAGE_STATS_ENABLED": "0",
        "RAY_ENABLE_UV_RUN_RUNTIME_ENV": "0",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
    }.items():
        monkeypatch.setenv(name, value)
    runtime = import_module("ray")
    if not isinstance(runtime, _Runtime):
        raise TypeError("Missing Ray actor protocol")
    runtime.init(address="local", num_cpus=2, include_dashboard=False)
    try:
        factory = runtime.remote(_Worker)
        a, b = factory.remote(), factory.remote()
        local = _Worker()
        expected = [
            Result.model_validate_json(local.run(level)[1]) for level in (0, 1)
        ]
        for result in expected:
            search = result.optimization
            assert search and search.validation and search.stochastic
            assert search.validation.values == {"shift": 2}
            assert search.validation.gain == pytest.approx(2)
        for actors in ((a, b), (b, a)):
            results = runtime.get(
                [actor.run.remote(i) for i, actor in enumerate(actors)],
                timeout=90,
            )
            assert len({pid for pid, _ in results}) == 2
            assert [
                Result.model_validate_json(data) for _, data in results
            ] == expected
    finally:
        runtime.shutdown()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
