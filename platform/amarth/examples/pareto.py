"""Run a constrained simulation and verify every point on its Pareto front."""

from amarth.scenario import simulate
from amarth.scenario_contract import Data, Plan, Result, Scope

NODE = "a" * 32


def allocate() -> Result:
    """Compare two production channels costing one unit per activation."""
    names = ("fast", "slow")
    plan = Plan.model_validate(
        {
            "version": 1,
            "seed": 13,
            "horizon": 1,
            "workers": 2,
            "budget": 4096,
            "replications": 1,
            "variables": [
                {"name": n, "value": 0, "min": 0, "max": 2, "mutable": True}
                for n in names
            ]
            + [{"name": "output", "value": 0}],
            "stages": [
                {
                    "id": "produce",
                    "method": "linear",
                    "version": "1",
                    "inputs": {n: n for n in names},
                    "outputs": {"result": "output"},
                    "options": {"weights": {"fast": 2, "slow": 1}},
                }
            ],
            "observe": ["output"],
            "variants": [
                {"name": "pilot", "changes": [{"variable": "slow", "value": 1}]}
            ],
            "optimization": {
                "version": 1,
                "decisions": [
                    {
                        "name": n,
                        "variable": n,
                        "values": [0, 1, 2],
                        "costs": [0, 1, 2],
                    }
                    for n in names
                ],
                "objectives": [
                    {
                        "name": "production",
                        "measure": {"metric": "output"},
                        "direction": "max",
                    },
                    {
                        "name": "expense",
                        "measure": {"metric": "cost"},
                        "direction": "min",
                    },
                ],
                "cost_limit": 3,
                "evaluations": 9,
            },
        }
    )
    scope = Scope(
        NODE,
        0,
        Data({}, {"fast": 0.0, "slow": 0.0, "output": 0.0}, 1, node=NODE),
    )
    return simulate(plan, (scope,), "b" * 64)


def main() -> None:
    """Verify the exact frontier using the cheapest assignments."""
    report = allocate().optimization
    assert report and report.exhaustive and report.status == "pareto"
    front = sorted(
        (c.cost, c.objectives["production"])
        for c in report.candidates
        if c.id in report.frontier
    )
    assert front == [(0, 0), (1, 2), (2, 4), (3, 5)]
    print(front)


if __name__ == "__main__":
    main()
