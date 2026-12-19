"""Contracts for deterministic, isolated and paired simulations."""

from collections.abc import Mapping
from pathlib import Path
from random import Random
from statistics import median
from threading import Event
from time import perf_counter_ns

import pytest
from amarth.scenario import simulate
from amarth.scenario_contract import (
    Data,
    Kernel,
    Method,
    Plan,
    Request,
    Scope,
    Stage,
)


def design(**changes: object) -> Plan:
    return Plan.model_validate(
        {
            **{
                "version": 1,
                "seed": 7,
                "horizon": 4,
                "replications": 32,
                "workers": 2,
                "budget": 8192,
                "variables": [
                    {
                        "name": "inflow",
                        "field": "reading",
                        "mutable": True,
                        "min": 0,
                        "max": 100,
                    },
                    {"name": "stock", "value": 0},
                    {
                        "name": "drain",
                        "value": 2,
                        "mutable": True,
                        "min": 0,
                        "max": 20,
                    },
                ],
                "stages": [
                    {
                        "id": "balance",
                        "method": "linear",
                        "version": "1",
                        "inputs": {
                            "inflow": "inflow",
                            "drain": "drain",
                            "stock": "stock",
                        },
                        "outputs": {"result": "stock"},
                        "options": {
                            "weights": {"stock": 1, "inflow": 1, "drain": -1},
                            "noise": 0.2,
                        },
                    }
                ],
                "observe": ["stock"],
                "target": {"variable": "stock", "op": "le", "threshold": 10},
                "variants": [
                    {
                        "name": "stress",
                        "changes": [
                            {
                                "variable": "inflow",
                                "value": 9,
                                "at": 1,
                                "until": 4,
                            },
                            {
                                "variable": "drain",
                                "value": 3,
                                "at": 2,
                                "when": {
                                    "variable": "stock",
                                    "op": "ge",
                                    "threshold": 3,
                                },
                            },
                        ],
                    }
                ],
            },
            **changes,
        }
    )


def source() -> Scope:
    return Scope(
        node="a" * 32,
        depth=0,
        data=Data(
            columns={"inflow": (2.0, 4.0)},
            values={"inflow": 3.0, "stock": 0.0, "drain": 2.0},
            horizon=4,
        ),
    )


def test_reproducible_paired_intervention() -> None:
    plan = design()
    scope = source()
    report = simulate(plan, (scope,), "b" * 64)
    assert report == simulate(plan, (scope,), "b" * 64)
    assert scope.data.values["stock"] == 0
    assert len(report.tables["scenario_risk"]) == 2
    assert len(report.tables["scenario_sensitivity"]) == 2
    ref, alt = report.tables["scenario_outcomes"]
    assert float(ref["mean"]) == pytest.approx(4, abs=0.5)
    assert float(alt["mean"]) == pytest.approx(25, abs=0.5)
    assert float(alt["delta"]) == pytest.approx(21)
    assert (
        report.tables == simulate(design(workers=1), (scope,), "b" * 64).tables
    )


def test_invalid_or_cancelled_trials_are_not_released() -> None:
    cancelled = Event()
    cancelled.set()
    with pytest.raises(InterruptedError):
        simulate(design(), (source(),), "b" * 64, cancel=cancelled)
    with pytest.raises(ValueError):
        design(
            variants=[
                {"name": "bad", "changes": [{"variable": "stock", "value": -1}]}
            ]
        )
    with pytest.raises(ValueError):
        simulate(design(budget=200), (source(),), "b" * 64)


def test_paired_ensembles_and_partial_reuse() -> None:
    plan = design(
        variants=[
            {"name": "old", "changes": [{"variable": "inflow", "value": 7}]}
        ]
    )
    first = simulate(plan, (source(),), "a" * 64)
    changed = plan.replay(
        Request.model_validate(
            {
                "variants": [
                    {
                        "name": "new",
                        "changes": [{"variable": "drain", "value": 1}],
                    },
                    {
                        "name": "old",
                        "changes": [
                            {"variable": "inflow", "value": 7, "until": 4}
                        ],
                    },
                ]
            }
        )
    )
    replay = simulate(changed, (source(),), "a" * 64, prior=first)
    assert replay.reused == ("reference", "old")
    assert replay.tables == simulate(changed, (source(),), "a" * 64).tables
    assert simulate(changed, (source(),), "a" * 64, prior=replay).reused == (
        "reference",
        "new",
        "old",
    )
    with pytest.raises(ValueError):
        simulate(plan, (source(),), "c" * 64, prior=first)
    with pytest.raises(ValueError):
        simulate(design(seed=8), (source(),), "a" * 64, prior=first)
    with pytest.raises(ValueError):
        simulate(plan, (source(),), "a" * 64, methods=())


def test_prior_tick_exchange_and_partition_bound_interventions() -> None:
    origin = source()
    peer = Scope("b" * 32, origin.depth, origin.data)
    experiment = design(
        links=[
            {
                "source": origin.node,
                "target": peer.node,
                "variable": "stock",
                "into": "inflow",
                "weight": 1,
            }
        ],
        variants=[
            {
                "name": "local",
                "changes": [
                    {
                        "variable": "inflow",
                        "value": 6,
                        "node": origin.node,
                        "at": 1,
                        "until": 1,
                    }
                ],
            }
        ],
    )
    report = simulate(experiment, (peer, origin), "a" * 64)
    baseline, local, changed, original = report.tables["scenario_outcomes"]
    assert baseline["node"] == peer.node and local["node"] == origin.node
    assert changed["delta"] == pytest.approx(9)
    assert original["delta"] == pytest.approx(3)
    with pytest.raises(ValueError):
        simulate(experiment, (origin,), "a" * 64)


def test_port_contract_and_deterministic_stages() -> None:
    class Difference:
        contract = Method(
            name="difference",
            version="2",
            assumptions=("constant_drain",),
            requirements=("inflow", "drain"),
            capabilities=("stress",),
            execution="per_tick",
            semantics="simulated",
            uncertainty=(),
            stochastic=False,
            modifiable=("inflow", "drain"),
        )

        def prepare(self, stage: Stage, data: Data) -> Kernel:
            return self

        def advance(
            self,
            inputs: Mapping[str, float],
            previous: Mapping[str, float],
            tick: int,
            rng: Random,
        ) -> Mapping[str, float]:
            return {"remaining": inputs["inflow"] - inputs["drain"]}

    method = Difference()
    stage = {
        "id": "external",
        "method": "difference",
        "version": "2",
        "inputs": {"inflow": "inflow", "drain": "drain"},
        "outputs": {"remaining": "stock"},
    }
    plan = design(stages=[stage])
    report = simulate(plan, (source(),), "a" * 64, methods=(method,))
    assert [row["mean"] for row in report.tables["scenario_outcomes"]] == [1, 6]
    assert "scenario_risk" not in report.tables
    with pytest.raises(ValueError):
        simulate(plan, (source(),), "a" * 64, methods=(method, method))
    method.contract = method.contract.model_copy(
        update={"modifiable": ("inflow",)}
    )
    with pytest.raises(ValueError):
        simulate(plan, (source(),), "a" * 64, methods=(method,))


@pytest.mark.parametrize("seed", range(6))
def test_sample_conservation_and_evidence_limits(seed: int) -> None:
    plan = design(
        seed=seed,
        variables=[
            {
                "name": "inflow",
                "field": "reading",
                "mutable": True,
                "min": 0,
                "max": 100,
                "spread": 0.4,
            },
            {"name": "stock", "value": 0},
            {"name": "drain", "value": 2, "mutable": True, "min": 0, "max": 20},
        ],
    )
    result = simulate(plan, (source(),), "a" * 64)
    for row in result.tables["scenario_outcomes"]:
        bins = [
            b
            for b in result.tables["scenario_distribution"]
            if b["scenario"] == row["scenario"]
        ]
        assert sum(int(b["count"]) for b in bins) == plan.replications
        assert float(row["p05"]) <= float(row["p50"]) <= float(row["p95"])
    for row in result.tables["scenario_risk"]:
        assert 0 <= float(row["probability"]) <= 1
        assert float(row["probability"]) + float(row["risk"]) == pytest.approx(
            1
        )


def test_simulation_work_measurement() -> None:
    """Compare equal seeded work and exact reuse, outside method import time."""
    plan = design(replications=128, budget=4096)
    scope = source()
    first = simulate(plan, (scope,), "a" * 64)
    for reuse in (False, True):
        current = first
        elapsed: list[float] = []
        for _ in range(7):
            start = perf_counter_ns()
            current = simulate(
                plan, (scope,), "a" * 64, prior=first if reuse else None
            )
            elapsed.append((perf_counter_ns() - start) / 1_000_000)
            assert first.tables == current.tables
        print(
            "scenario measurement",
            reuse,
            "median_ms",
            median(elapsed),
            "max_ms",
            max(elapsed),
            "samples",
            len(elapsed),
            "bytes",
            len(current.model_dump_json()),
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [
                __file__,
                "--import-mode=importlib",
                "--capture=no",
                f"--rootdir={Path(__file__).parent}",
            ]
        )
    )
