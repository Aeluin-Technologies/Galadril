"""Cross the discovery, process, replay and cancellation boundaries."""

import asyncio
from collections.abc import Mapping
from pathlib import Path
from random import Random
from threading import Event

import pytest
from amarth.scenario_contract import Data, Kernel, Method, Simulator, Stage
from galadril_inference.models.process import ObjectCentricProcess
from galadril_inference.partition.contracts import Plan, Snapshot
from galadril_inference.partition.execution import Job, execute
from galadril_vision.adapters.inference import run_admitted
from galadril_vision.adapters.scenarios import run_scenario


def _process() -> Job:
    plan = Plan.model_validate(
        {
            "features": ["event", "activity", "objects", "end_ms", "start_ms"],
            "version": "1.0.0",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {
                "series": "cases",
                "parameters": {"optional": "start_ms", "no_rework": True},
            },
        }
    )
    rows = Snapshot.model_validate(
        [
            {
                "event": str(i),
                "activity": "a",
                "objects": ["resource"],
                "group": "one",
                "start_ms": i * 2,
                "end_ms": i * 2 + 2,
            }
            for i in range(10)
        ]
    )
    return Job(plan, rows)


def _experiment(measure: str = "summary.processing_ms") -> dict[str, object]:
    return {
        "version": 1,
        "variables": [
            {"name": "work", "metric": measure},
            {
                "name": "factor",
                "value": -1,
                "mutable": True,
                "min": -2,
                "max": 0,
            },
            {"name": "balance", "value": 0},
        ],
        "stages": [
            {
                "id": "stress",
                "method": "linear",
                "version": "1",
                "inputs": {"work": "work", "factor": "factor"},
                "outputs": {"result": "balance"},
                "options": {"weights": {"work": 1, "factor": 10}},
            }
        ],
        "observe": ["balance"],
        "variants": [
            {"name": "trial", "changes": [{"variable": "factor", "value": 0}]}
        ],
    }


def test_discovery_tables_pin_replay_to_its_origin() -> None:
    job = _process()
    model = ObjectCentricProcess()
    evidence = execute(model, job.plan, job.snapshot)
    assert evidence.discovery and evidence.discovery.findings
    plan = _experiment()
    first = run_scenario(
        plan, None, None, model, job, evidence, ("tenant", "v1"), Event()
    )
    assert [row["mean"] for row in first.tables["scenario_outcomes"]] == [
        10,
        20,
    ]
    proposal = {
        "variants": [
            {
                "name": "alternative",
                "changes": [{"variable": "factor", "value": -2}],
            }
        ]
    }
    parent = first.model_dump(mode="json", exclude_none=True)
    updated = run_scenario(
        plan, proposal, parent, model, job, evidence, ("tenant", "v1"), Event()
    )
    assert updated.reused == ("reference",)
    assert [row["mean"] for row in updated.tables["scenario_outcomes"]] == [
        10,
        0,
    ]
    assert first.reference == updated.reference
    for identity in (("other", "v1"), ("tenant", "v2")):
        with pytest.raises(ValueError):
            run_scenario(
                plan, proposal, parent, model, job, evidence, identity, Event()
            )
    with pytest.raises(ValueError):
        run_scenario(
            plan,
            proposal,
            None,
            model,
            job,
            evidence,
            ("tenant", "v1"),
            Event(),
        )
    for missing in ("unknown", "summary.unknown", "absent.time"):
        with pytest.raises(ValueError):
            run_scenario(
                _experiment(missing),
                None,
                None,
                model,
                job,
                evidence,
                ("tenant", "v1"),
                Event(),
            )


def test_deployed_estimator_can_supply_its_own_methods() -> None:
    class Filter:
        contract = Method(
            name="floor",
            version="7",
            capabilities=("stress",),
            assumptions=("nonnegative",),
            requirements=("value", "limit"),
            modifiable=("limit",),
            execution="per_tick",
            semantics="simulated",
            uncertainty=(),
            stochastic=False,
        )

        def prepare(self, stage: Stage, data: Data) -> Kernel:
            if (
                stage.options
                or stage.inputs.keys() != {"value", "limit"}
                or stage.outputs.keys() != {"amount"}
            ):
                raise ValueError("Invalid floor ports")
            return self

        def advance(
            self,
            inputs: Mapping[str, float],
            previous: Mapping[str, float],
            tick: int,
            rng: Random,
        ) -> Mapping[str, float]:
            return {"amount": max(inputs["limit"], inputs["value"])}

    class ExtendedProcess(ObjectCentricProcess):
        def scenario_methods(self) -> tuple[Simulator, ...]:
            return (Filter(),)

    model = ExtendedProcess()
    job = _process()
    evidence = execute(model, job.plan, job.snapshot)
    plan = _experiment()
    plan["variables"] = [
        {"name": "work", "metric": "summary.events"},
        {"name": "factor", "value": 5, "mutable": True, "min": 0, "max": 30},
        {"name": "balance", "value": 0},
    ]
    plan["stages"] = [
        {
            "id": "minimum",
            "method": "floor",
            "version": "7",
            "inputs": {"value": "work", "limit": "factor"},
            "outputs": {"amount": "balance"},
        }
    ]
    plan["variants"] = [
        {"name": "minimum", "changes": [{"variable": "factor", "value": 20}]}
    ]
    result = run_scenario(
        plan, None, None, model, job, evidence, ("tenant", "v1"), Event()
    )
    assert [r["mean"] for r in result.tables["scenario_outcomes"]] == [10, 20]
    with pytest.raises(ValueError):
        run_scenario(
            plan,
            None,
            None,
            ObjectCentricProcess(),
            job,
            evidence,
            ("tenant", "v1"),
            Event(),
        )


def test_cancellation_drains_before_returning() -> None:
    async def cancel() -> None:
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        stopped = Event()
        drained = Event()

        def run() -> None:
            loop.call_soon_threadsafe(ready.set)
            if stopped.wait(3):
                drained.set()

        task = asyncio.create_task(
            run_admitted("experiment", run, cancel=stopped)
        )
        await ready.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stopped.is_set() and drained.is_set()

    asyncio.run(cancel())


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
