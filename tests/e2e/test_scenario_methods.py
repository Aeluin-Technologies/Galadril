"""Exercise distinct scientific semantics in one deployed simulation."""

import sys

import pytest
from clients import ONTOLOGY_ID
from gateway_scenario import gateway_scenario
from gol_authoring import gol_access
from scenario_engine import deploy, scalar, table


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
        "serversB": 1,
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
                "inputs": {name: name for name in (*line_inputs, "serversA")},
                "outputs": {name: name for name in timings},
                "options": {},
            },
        ],
        "observe": ["y", *timings],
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


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
