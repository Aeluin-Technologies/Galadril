"""Identify a direct effect and replay an individual intervention."""

from datetime import UTC, datetime, timedelta
from random import Random

from amarth.observations import Observation, ObservationWindow
from amarth.study import Investigation, investigate


def population() -> ObservationWindow:
    """Generate an observed common cause and a known treatment coefficient."""
    random = Random(107)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    step = timedelta(seconds=1)
    rows: list[Observation] = []
    for i in range(512):
        z = random.gauss(0, 1)
        x = z + random.gauss(0, 1)
        y = 2 * x + 3 * z + random.gauss(0, 0.1)
        rows.append(
            Observation(
                observation_id=str(i),
                graph_node_id="unit",
                observed_at=start + i * step,
                observation_type="sample",
                scalar_values={"x": x, "y": y, "z": z},
            )
        )
    return ObservationWindow(
        start=start,
        end=start + len(rows) * step,
        bucket=step,
        observations=tuple(rows),
    )


def main() -> None:
    """Estimate the effect of moving treatment from zero to one."""
    plan = Investigation.model_validate(
        {
            "version": 1,
            "variables": [{"name": n, "feature": "sample." + n} for n in "zxy"],
            "treatment": "x",
            "outcome": "y",
            "control": 0.0,
            "intervention": 1.0,
            "graphs": [
                {
                    "name": "adjusted",
                    "edges": [
                        {"source": s, "target": t}
                        for s, t in ("zx", "zy", "xy")
                    ],
                    "assumptions": [
                        "causal_sufficiency",
                        "linear_additive",
                        "independent_errors",
                    ],
                }
            ],
        }
    )
    window = population()
    report = investigate(plan, window)
    effects = {
        r.kind: r.value
        for r in report.records
        if r.graph == "adjusted" and r.scale == 1 and r.value is not None
    }
    last = window.observations[-1].scalar_values
    assert abs(effects["total"] - 2) < 0.1
    assert abs(effects["intervention"] - 2) < 0.6
    assert (
        abs(effects["counterfactual"] - (last["y"] + 2 * (1 - last["x"])))
        < 0.15
    )
    for kind in ("total", "intervention", "counterfactual"):
        print(kind, round(effects[kind], 4))


if __name__ == "__main__":
    main()
