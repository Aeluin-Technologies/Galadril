"""Compose noisy production and stock accumulation under a paired intervention."""

from math import isclose

from amarth.scenario import simulate
from amarth.scenario_contract import Data, Plan, Scope


def design() -> Plan:
    """A two-stage recurrence using the same innovations for both variants."""
    return Plan.model_validate(
        {
            "version": 1,
            "seed": 37,
            "horizon": 4,
            "replications": 64,
            "workers": 2,
            "budget": 16384,
            "variables": [
                {
                    "name": "rate",
                    "value": 2,
                    "mutable": True,
                    "min": 1,
                    "max": 5,
                },
                {"name": "output", "value": 0},
                {"name": "stock", "value": 0},
            ],
            "stages": [
                {
                    "id": "produce",
                    "method": "linear",
                    "version": "1",
                    "inputs": {"rate": "rate"},
                    "outputs": {"result": "output"},
                    "options": {"weights": {"rate": 1}, "noise": 0.2},
                },
                {
                    "id": "accumulate",
                    "method": "linear",
                    "version": "1",
                    "inputs": {"stock": "stock", "flow": "output"},
                    "outputs": {"result": "stock"},
                    "options": {"weights": {"stock": 1, "flow": 1}},
                },
            ],
            "observe": ["stock"],
            "variants": [
                {
                    "name": "faster",
                    "changes": [{"variable": "rate", "value": 3}],
                }
            ],
        }
    )


def main() -> None:
    """Check uncertainty and the exact paired contrast."""
    plan = design()
    scope = Scope(
        node="a" * 32,
        depth=0,
        data=Data(
            columns={},
            values={"rate": 2.0, "output": 0.0, "stock": 0.0},
            horizon=4,
        ),
    )
    report = simulate(plan, (scope,), "b" * 64)
    baseline, faster = report.tables["scenario_outcomes"]
    assert float(baseline["p05"]) < 8 < float(baseline["p95"])
    assert isclose(float(faster["delta"]), 4.0)
    print(baseline, faster)


if __name__ == "__main__":
    main()
