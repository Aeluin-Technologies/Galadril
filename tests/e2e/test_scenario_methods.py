"""Exercise distinct scientific semantics in one deployed simulation."""

import sys

import pytest
from assertions import require_mapping, require_sequence
from clients import ONTOLOGY_ID
from gateway_scenario import gateway_scenario
from gol_authoring import gol_access
from scenario_engine import (
    advance,
    decision,
    deploy,
    optimization,
    rollout,
    scalar,
    table,
)


@pytest.fixture
def anyio_backend() -> str:
    """Run database and broker clients on asyncio."""
    return "asyncio"


def _source() -> str:
    return f"""ontology {ONTOLOGY_ID} version "1.0.0" {{
        entity Sample {{ field x: i64; field z: i64; field reading: f64; }}
        entity E2EObservation {{ field pipeline_id: String; field step_id: String; field partition_report: String; }}
        {gol_access("Sample")}
        {gol_access("E2EObservation")}
    }}"""


def _experiment() -> dict[str, object]:
    line_inputs = {
        "jobs": 20,
        "interval": 1,
        "first": 4,
        "second": 2,
    }
    timings = ("waitA", "waitB", "makespan")
    return {
        "version": 1,
        "seed": 7,
        "horizon": 1,
        "replications": 1,
        "workers": 1,
        "budget": 8192,
        "variables": [
            *(
                {
                    "name": name,
                    "field": name,
                    "mutable": True,
                    "min": -2,
                    "max": 2,
                }
                for name in ("x", "z")
            ),
            {"name": "y", "field": "reading"},
            *(
                {"name": name, "value": value}
                for name, value in line_inputs.items()
            ),
            {
                "name": "serversA",
                "value": 1,
                "mutable": True,
                "min": 1,
                "max": 4,
            },
            {
                "name": "serversB",
                "value": 1,
                "mutable": True,
                "min": 1,
                "max": 2,
            },
            *({"name": name, "value": 0} for name in timings),
        ],
        "stages": [
            {
                "id": "joint",
                "method": "intervention",
                "version": "1",
                "inputs": {"x": "x", "z": "z"},
                "outputs": {"y": "y"},
                "options": {
                    "edges": [["x", "y"], ["z", "y"]],
                    "assumptions": [
                        "causal_sufficiency",
                        "independent_errors",
                        "linear_additive",
                    ],
                },
            },
            {
                "id": "flow",
                "method": "queue",
                "version": "1",
                "inputs": {
                    name: name
                    for name in (*line_inputs, "serversA", "serversB")
                },
                "outputs": {name: name for name in timings},
                "options": {},
            },
        ],
        "observe": ["y", *timings],
        "optimization": {
            "version": 1,
            "batch": 2,
            "evaluations": 6,
            "decisions": [
                {
                    "name": "upstream",
                    "variable": "serversA",
                    "values": [1, 2, 4],
                    "costs": [0, 1, 3],
                },
                {
                    "name": "downstream",
                    "variable": "serversB",
                    "values": [1, 2],
                    "costs": [0, 1],
                },
            ],
            "objectives": [
                {
                    "name": "time",
                    "measure": {"metric": "makespan"},
                    "direction": "min",
                },
                {
                    "name": "price",
                    "measure": {"metric": "cost"},
                    "direction": "min",
                },
            ],
        },
        "variants": [
            {
                "name": "combined",
                "changes": [
                    {"variable": "x", "value": 1},
                    {"variable": "z", "value": 1},
                    {"variable": "serversA", "value": 4},
                ],
            }
        ],
    }


def _check_capacity_search(report: dict[str, object]) -> None:
    """Compare every allocation with FCFS completion times and the physical bound."""
    search = optimization(report)
    assert search["exhaustive"] is True and search["stochastic"] is False
    assert search["status"] == "pareto"
    assert search["evaluated"] == search["cardinality"] == 6
    assert len(require_sequence(search["rounds"], "rounds")) == 3
    rows = table(report, "solutions")
    assert len(rows) == 6
    # The last arrival cannot finish before both services, even with no wait.
    lower_bound = 19 + 4 + 2
    assert {
        (
            scalar(row, "decision_upstream"),
            scalar(row, "decision_downstream"),
        ): (scalar(row, "objective_time"), scalar(row, "objective_price"))
        for row in rows
    } == {
        (1, 1): (82, 0),
        (1, 2): (82, 1),
        (2, 1): (44, 1),
        (2, 2): (43, 2),
        (4, 1): (44, 3),
        (4, 2): (lower_bound, 4),
    }
    frontier = [row for row in rows if row["frontier"] == 1]
    assert {row["scenario"] for row in frontier} == set(
        require_sequence(search["frontier"], "frontier")
    )
    assert {row["cost"] for row in frontier} == {0, 1, 2, 4}
    (winner,) = (row for row in rows if row["selected"] == 1)
    assert winner["scenario"] == search["selected"]
    assert winner["objective_time"] == lower_bound
    candidates = [
        require_mapping(item, "allocation")
        for item in require_sequence(search["candidates"], "candidates")
    ]
    waits: dict[int, float] = {}
    for allocation in candidates:
        values = require_mapping(allocation["values"], "controls")
        if values["upstream"] == 4:
            for item in require_sequence(allocation["outcomes"], "results"):
                outcome = require_mapping(item, "result")
                if outcome["metric"] == "waitB":
                    waits[int(scalar(values, "downstream"))] = scalar(
                        outcome, "value"
                    )
    assert waits == {1: 9.5, 2: 0.0}


@pytest.mark.anyio
async def test_joint_do_and_two_station_line() -> None:
    """Recover a known joint effect and the downstream bottleneck after adding capacity."""
    plan: dict[str, object] = {
        "version": "1.0.0",
        "features": ["reading"],
        "axes": [{"field": name, "kind": "category"} for name in ("x", "z")],
        "budget": 32,
    }
    rows: list[dict[str, object]] = [
        {"x": str(x), "z": str(z), "reading": 2 * x + 3 * z + error}
        for error in (-0.5, 0.5)
        for x in range(-2, 3)
        for z in range(-2, 3)
    ]
    async with gateway_scenario() as host:
        _, report = await deploy(host, _source(), plan, _experiment(), rows)
        assert report["aggregate"] == {"location": 0.0}
        _check_capacity_search(report)
        outcomes = table(report, "outcomes")
        baseline = {"y": 0.0, "waitA": 28.5, "waitB": 0.0, "makespan": 82.0}
        changed = {"y": 5.0, "waitA": 0.0, "waitB": 9.5, "makespan": 44.0}
        assert len(outcomes) == 8
        for arm, expected in (("reference", baseline), ("combined", changed)):
            results = {
                str(row["metric"]): row
                for row in outcomes
                if row["scenario"] == arm
            }
            assert results.keys() == expected.keys()
            for metric, value in expected.items():
                row = results[metric]
                assert row["depth"] == 0 and row["samples"] == 1
                assert row["semantics"] == (
                    "causal_intervention" if metric == "y" else "simulated"
                )
                assert scalar(row, "mean") == pytest.approx(value)
                assert scalar(row, "delta") == pytest.approx(
                    value - baseline[metric]
                )

        # A partial pilot of a cheaper Pareto alternative cannot certify an effect.
        (other,) = (
            row for row in table(report, "solutions") if row["cost"] == 2
        )
        assert other["frontier"] == 1 and other["selected"] == 0
        node = str(outcomes[0]["node"])
        executed = await rollout(
            host,
            report,
            1,
            "makespan",
            43,
            [node],
            fraction=0.5,
            alternative=str(other["scenario"]),
        )
        recorded = await advance(
            host,
            executed,
            5,
            "learning",
            "observe",
            rows=[
                {
                    "unit": f"line{i}",
                    "node": node,
                    "at_ms": int(scalar(executed, "observed_ms")) + 1,
                    "context": "day",
                    "arm": "chosen" if i % 2 else "reference",
                    "value": value,
                    "propensity": 0.5,
                }
                for i, value in enumerate((82, 43, 82, None))
            ],
        )
        evaluation = require_mapping(
            decision(recorded)["evaluation"], "evaluation"
        )
        assert (
            evaluation["status"] == "abstained" and evaluation["missing"] == 1
        )
        reasons = require_sequence(evaluation["reasons"], "abstention reasons")
        assert "partial_execution" in reasons and "missing_outcome" in reasons
        assert evaluation["effect"] is None and not evaluation["policies"]
        assert evaluation["proposal"] is None


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
