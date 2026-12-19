"""Known systems for isolated scientific scenarios."""

from pathlib import Path
from random import Random

import pytest
from amarth.scenario import simulate
from amarth.scenario_contract import Data, Kernel, Plan, Scope, Stage
from amarth.scenario_methods import scientific_methods


def _fit(stage: Stage, data: Data) -> Kernel:
    (adapter,) = (
        m for m in scientific_methods() if m.contract.name == stage.method
    )
    return adapter.prepare(stage, data)


def _line() -> Kernel:
    stage = Stage(
        id="flow",
        method="queue",
        version="1",
        inputs={
            name: name
            for name in (
                "jobs",
                "interval",
                "first",
                "second",
                "serversA",
                "serversB",
            )
        },
        outputs={name: name for name in ("waitA", "waitB", "makespan")},
        options={},
    )
    return _fit(stage, Data(columns={}, values={}, horizon=1))


def test_capacity_moves_pressure_downstream() -> None:
    line = _line()
    inputs = dict(
        jobs=20.0,
        interval=1.0,
        first=4.0,
        second=2.0,
        serversA=1.0,
        serversB=1.0,
    )
    assert line.advance(inputs, {}, 1, Random(7)) == {
        "waitA": 28.5,
        "waitB": 0.0,
        "makespan": 82.0,
    }
    changed = dict(inputs, serversA=4.0)
    assert line.advance(changed, {}, 1, Random(7)) == {
        "waitA": 0.0,
        "waitB": 9.5,
        "makespan": 44.0,
    }
    assert line.advance(dict(changed, serversB=2.0), {}, 1, Random(7)) == {
        "waitA": 0.0,
        "waitB": 0.0,
        "makespan": 25.0,
    }
    for invalid in [
        dict(inputs, jobs=1e9),
        dict(inputs, serversA=0.0),
        dict(inputs, serversB=1.1),
        dict(inputs, interval=-1.0),
    ]:
        with pytest.raises(ValueError):
            line.advance(invalid, {}, 1, Random(7))


def _system(
    method: str, *, hidden: bool = False, singular: bool = False
) -> Kernel:
    x = tuple(float(i % 5 - 2) for i in range(50))
    z = x if singular else tuple(float(i // 5 % 5 - 2) for i in range(50))
    y = tuple(
        2 * a + 3 * b + (0.5 if i >= 25 else -0.5)
        for i, (a, b) in enumerate(zip(x, z, strict=True))
    )
    stage = Stage(
        id="joint",
        method=method,
        version="1",
        inputs={"x": "x", "z": "z"},
        outputs={"y": "y"},
        options={
            "edges": [["x", "y"], ["z", "y"], ["u", "x"], ["u", "y"]]
            if hidden
            else [["x", "y"], ["z", "y"]],
            "assumptions": [
                "causal_sufficiency",
                "independent_errors",
                "linear_additive",
            ],
        },
    )
    return _fit(
        stage,
        Data(
            columns={"x": x, "y": y, "z": z},
            values={"x": 0.0, "y": 0.0, "z": 0.0},
            horizon=1,
        ),
    )


def test_joint_intervention_and_factual_disturbance() -> None:
    for method, baseline in (("intervention", 0.0), ("counterfactual", 0.5)):
        model = _system(method)
        for a, b in ((1.0, 1.0), (-2.0, 0.0), (0.0, 2.0), (0.5, -1.5)):
            output = model.advance({"x": a, "z": b}, {}, 1, Random(7))
            assert output["y"] == pytest.approx(2 * a + 3 * b + baseline)
        with pytest.raises(ValueError):
            model.advance({"x": 3.0, "z": 1.0}, {}, 1, Random(7))


def test_unidentified_joint_interventions_fail_closed() -> None:
    with pytest.raises(ValueError):
        _system("intervention", hidden=True)
    with pytest.raises(ValueError):
        _system("counterfactual", singular=True)


def test_adjustment_requires_variation_after_conditioning() -> None:
    """A treatment fixed by its observed parent violates positivity."""
    stage = Stage(
        id="adjust",
        method="intervention",
        version="1",
        inputs={"dose": "x"},
        outputs={"response": "y"},
        options={
            "edges": [["z", "x"], ["z", "y"], ["x", "y"]],
            "assumptions": [
                "causal_sufficiency",
                "independent_errors",
                "linear_additive",
            ],
        },
    )
    x = tuple(float(i % 5 - 2) for i in range(25))
    z = tuple(float(i // 5 - 2) for i in range(25))
    y = tuple(2 * a + 3 * b for a, b in zip(x, z, strict=True))
    data = Data(
        columns={"x": x, "y": y, "z": z},
        values={"x": 0.0, "y": 0.0, "z": 0.0},
        horizon=1,
    )
    model = _fit(stage, data)
    assert model.advance({"dose": 1.0}, {}, 1, Random(9))[
        "response"
    ] == pytest.approx(2.0)
    with pytest.raises(ValueError):
        model.advance({"dose": 3.0}, {}, 1, Random(9))
    fixed = Data(
        columns={"x": x, "y": y, "z": x}, values=data.values, horizon=1
    )
    with pytest.raises(ValueError):
        _fit(stage, fixed)

    # Even when each outcome regressor is estimable on its own, no
    # treatment variation remains after conditioning on z.
    unadjusted = Stage.model_validate(
        {
            **stage.model_dump(),
            "options": {
                **stage.options,
                "edges": [["z", "x"], ["x", "y"]],
            },
        }
    )
    with pytest.raises(ValueError, match="Singular causal mechanism"):
        _fit(unadjusted, fixed)


def test_clamping_mediator_blocks_indirect_path() -> None:
    stage = Stage(
        id="path",
        method="intervention",
        version="1",
        inputs={"dose": "x", "mediator": "z"},
        outputs={"response": "y"},
        options={
            "edges": [["x", "z"], ["x", "y"], ["z", "y"]],
            "assumptions": [
                "causal_sufficiency",
                "independent_errors",
                "linear_additive",
            ],
        },
    )
    x = tuple(float(i % 5 - 2) for i in range(25))
    z = tuple(a + i // 5 - 2 for i, a in enumerate(x))
    y = tuple(2 * a + 3 * b for a, b in zip(x, z, strict=True))
    data = Data(columns={"x": x, "z": z, "y": y}, values={}, horizon=1)
    model = _fit(stage, data)
    result = model.advance({"dose": 1.0, "mediator": 0.0}, {}, 1, Random(5))
    assert result["response"] == pytest.approx(2.0)
    # Both values are inside their marginal ranges but outside joint support.
    with pytest.raises(ValueError, match="Unsupported joint"):
        model.advance({"dose": -2.0, "mediator": 2.0}, {}, 1, Random(5))


def test_queue_capacity_cannot_delay_the_last_completion() -> None:
    model = _line()
    for jobs in (1, 21, 256):
        for interval in (0.0, 0.5, 6.0):
            previous = float("inf")
            for servers in (1, 2, 4, 8, 64):
                inputs = dict(
                    jobs=float(jobs),
                    interval=interval,
                    first=4.0,
                    second=2.0,
                    serversA=float(servers),
                    serversB=2.0,
                )
                output = model.advance(inputs, {}, 1, Random(3))
                assert min(output["waitA"], output["waitB"]) >= 0
                assert (
                    (jobs - 1) * interval + 6 <= output["makespan"] <= previous
                )
                previous = output["makespan"]


def _forecast_plan(*, writable: bool = False) -> Plan:
    return Plan.model_validate(
        {
            "version": 1,
            "seed": 7,
            "horizon": 3,
            "replications": 2,
            "workers": 2,
            "budget": 32,
            "variables": [
                {
                    "name": "path",
                    "metric": "estimate",
                    "mutable": writable,
                    "min": 0,
                    "max": 20,
                },
                {
                    "name": "offset",
                    "value": 0,
                    "mutable": True,
                    "min": -5,
                    "max": 5,
                },
                {"name": "projection", "value": 0},
            ],
            "stages": [
                {
                    "id": "future",
                    "method": "conditional_forecast",
                    "version": "1",
                    "inputs": {"curve": "path", "shift": "offset"},
                    "outputs": {"result": "projection"},
                    "options": {},
                }
            ],
            "observe": ["projection"],
            "target": {"variable": "projection", "op": "ge", "threshold": 10},
            "variants": [
                {
                    "name": "late",
                    "changes": [{"variable": "offset", "value": -2, "at": 2}],
                }
            ],
        }
    )


def _forecast_source(points: tuple[float, ...]) -> Scope:
    return Scope(
        node="c" * 32,
        depth=0,
        data=Data(
            columns={},
            curves={"path": points},
            values={"path": 6.0, "offset": 0.0, "projection": 0.0},
            horizon=3,
        ),
    )


def test_conditional_path_uses_planned_coordinates_without_risk_conversion() -> (
    None
):
    scope = _forecast_source((7.0, 12.0, 8.0, 15.0))
    result = simulate(_forecast_plan(), (scope,), "a" * 64)
    assert "scenario_risk" not in result.tables
    for row in result.tables["scenario_outcomes"]:
        assert row["semantics"] == "conditional_forecast"
    assert {
        (row["scenario"], row["tick"]): row["mean"]
        for row in result.tables["scenario_trajectory"]
    } == {
        ("reference", 1): 7,
        ("reference", 2): 12,
        ("reference", 3): 8,
        ("late", 1): 7,
        ("late", 2): 10,
        ("late", 3): 6,
    }


def test_forecast_requires_complete_read_only_path() -> None:
    for points in ((), (3.0, 4.0), (1.0, float("nan"), 3.0)):
        with pytest.raises(ValueError):
            simulate(_forecast_plan(), (_forecast_source(points),), "a" * 64)
    with pytest.raises(ValueError, match="Read-only input"):
        simulate(
            _forecast_plan(writable=True),
            (_forecast_source((1.0, 2.0, 3.0)),),
            "a" * 64,
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [
                __file__,
                "--import-mode=importlib",
                f"--rootdir={Path(__file__).parent}",
            ]
        )
    )
