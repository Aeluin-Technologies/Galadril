"""Cross the discovery, process, replay and cancellation boundaries."""

import asyncio
from collections.abc import Mapping
from pathlib import Path
from random import Random
from threading import Event

import pytest
from amarth.optimization_contract import (
    Problem,
    Progress,
    Solver,
    SolverContract,
)
from amarth.scenario import Linear
from amarth.scenario_contract import (
    Data,
    Kernel,
    Method,
    Result,
    Simulator,
    Stage,
)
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


def test_review_process_opportunity_before_authorized_search() -> None:
    job = _process()
    model = ObjectCentricProcess()
    evidence = execute(model, job.plan, job.snapshot)
    plan = _experiment()
    plan["target"] = {"variable": "balance", "op": "le", "threshold": 5}

    def run(
        revision: str,
        prior: object = None,
        replacement: object = None,
    ) -> Result:
        return run_scenario(
            plan,
            replacement,
            prior,
            model,
            job,
            evidence,
            ("tenant", revision),
            Event(),
        )

    draft = run("v1")
    assert draft.optimization is None
    assert draft.proposal is not None
    assert [(d.name, d.variable) for d in draft.proposal.decisions] == [
        ("factor", "factor")
    ]
    assert any(
        item.source == "diagnostic"
        and item.node == evidence.nodes[0].key
        and item.metric == "work"
        and item.value == 20
        and item.levers == ("factor",)
        for item in draft.opportunities
    )
    change = {"variants": plan["variants"]}
    with pytest.raises(ValueError):
        run(
            "v1", draft.model_dump(), {**change, "optimization": draft.proposal}
        )

    plan["optimization"] = {
        **draft.proposal.model_dump(),
        "evaluations": 1,
        "batch": 1,
    }
    result = run("v2")
    search = result.optimization
    assert search and search.evaluated == 1 and search.opportunities
    parent = result.model_dump(mode="json")
    continued = run("v2", parent, change).optimization
    assert continued and continued.reused == 1 and continued.evaluated == 2
    assert continued.candidates[0] == search.candidates[0]
    with pytest.raises(ValueError):
        run("v3", parent, change)
    plan["budget"] = 2
    with pytest.raises(ValueError):
        run("v2")


def test_decision_is_an_append_only_protocol_over_the_original_search() -> None:
    from amarth.decision_memory import advance

    job = _process()
    model = ObjectCentricProcess()
    evidence = execute(model, job.plan, job.snapshot)
    node = evidence.nodes[0].key
    plan = _experiment()
    plan["optimization"] = {
        "version": 1,
        "decisions": [
            {"name": "effort", "variable": "factor", "values": [-2, 0]}
        ],
        "objectives": [
            {
                "name": "time",
                "direction": "min",
                "measure": {"metric": "balance"},
            }
        ],
    }
    result = run_scenario(
        plan, None, None, model, job, evidence, ("tenant", "revision"), Event()
    )
    assert result.optimization and result.optimization.selected == "c0"
    protocol = {
        "indicator": "balance",
        "nodes": [node],
        "population": "jobs",
        "objective": "min",
        "threshold": 5,
        "horizon_ms": 100,
        "grace_ms": 10,
        "cost_weight": 0,
        "design": "observational",
        "assumptions": [],
        "method": "paired_policy",
        "method_version": "1",
    }

    def apply(
        previous: object, stamp: int, kind: str, **payload: object
    ) -> dict[str, object]:
        return advance(
            result,
            previous,
            {"version": 1, "kind": kind, **payload},
            parent=f"{stamp:064x}",
            request_id=f"00000000-0000-4000-8000-{stamp:012d}",
            at_ms=stamp,
        ).model_dump(mode="json")

    study = {
        "entity": "case",
        "run": "b" * 64,
        "graph": "graph",
        "digest": "f" * 64,
    }
    registered = apply(None, 1, "register", protocol=protocol, study=study)
    assert registered["study"] == study
    with pytest.raises(ValueError):
        apply(
            None,
            1,
            "register",
            protocol=protocol,
            study={**study, "digest": None},
        )
    approved = apply(
        registered, 2, "approve", candidate="c1", reason="Lower disruption"
    )
    executed = apply(approved, 3, "execute", fraction=0.5, receipt="receipt-1")
    assert approved["approved"] == {
        "candidate": "c1",
        "reason": "Lower disruption",
    }
    assert executed["study"] == study
    assert registered["approved"] is None
    assert executed["proof"] == result.optimization.proof
    for previous in (None, registered, approved, executed):
        with pytest.raises(ValueError):
            apply(previous, 5, "freeze")
    for candidate in ("c2", "reference", "bogus"):
        with pytest.raises(ValueError):
            apply(registered, 2, "approve", candidate=candidate, reason="No")
    with pytest.raises(ValueError):
        apply(registered, 2, "register", protocol=protocol)
    with pytest.raises(ValueError):
        apply(
            registered,
            2,
            "approve",
            candidate="c0",
            reason="Yes",
            protocol=protocol,
        )
    with pytest.raises(ValueError):
        apply(approved, 3, "execute", fraction=1.1, receipt="receipt-1")
    row = {
        "node": node,
        "unit": "one",
        "context": "regular",
        "at_ms": 104,
        "value": None,
        "arm": "chosen",
        "propensity": None,
    }
    for at in (0, 3, 114, 200):
        with pytest.raises(ValueError):
            apply(executed, 150, "observe", rows=[{**row, "at_ms": at}])
    for patch in ({"node": "0" * 32}, {"late": False}, {"arm": "simulated"}):
        with pytest.raises(ValueError):
            apply(executed, 110, "observe", rows=[{**row, **patch}])
    observed = apply(executed, 110, "observe", rows=[row])
    assert observed["samples"] == [{**row, "late": True}]
    assert executed["samples"] == []
    with pytest.raises(ValueError):
        apply(observed, 111, "observe", rows=[row])
    with pytest.raises(ValueError):
        apply({**executed, "proof": "e" * 64}, 110, "observe", rows=[row])


def test_forward_window_rejects_reuse_and_deterministic_hits_are_not_probabilities() -> (
    None
):
    from amarth.decision_contract import RANDOMIZATION
    from amarth.decision_memory import Memory, advance

    job = _process()
    model = ObjectCentricProcess()
    evidence = execute(model, job.plan, job.snapshot)
    node = evidence.nodes[0].key
    plan = _experiment()
    plan["optimization"] = {
        "version": 1,
        "decisions": [
            {"name": "effort", "variable": "factor", "values": [-2, 0]}
        ],
        "objectives": [
            {
                "name": "hit",
                "direction": "max",
                "measure": {
                    "metric": "balance",
                    "level": 0,
                    "statistic": "success",
                    "success": {"op": "le", "threshold": 0},
                },
            }
        ],
    }
    result = run_scenario(
        plan, None, None, model, job, evidence, ("tenant", "revision"), Event()
    )

    def append(
        previous: Memory | None, stamp: int, kind: str, **payload: object
    ) -> Memory:
        return advance(
            result,
            previous,
            {"version": 1, "kind": kind, **payload},
            parent=f"{stamp:064x}",
            request_id=f"00000000-0000-4000-8000-{stamp:012d}",
            at_ms=stamp,
        )

    protocol = {
        "indicator": "balance",
        "nodes": [node],
        "population": "jobs",
        "objective": "min",
        "threshold": 0,
        "horizon_ms": 100,
        "grace_ms": 10,
        "cost_weight": 0,
        "design": "randomized",
        "assumptions": list(RANDOMIZATION),
        "method": "paired_policy",
        "method_version": "1",
    }
    start = append(None, 1, "register", protocol=protocol)
    chosen = append(start, 2, "approve", candidate="c0", reason="Trial")
    execution = append(chosen, 3, "execute", fraction=1, receipt="r1")

    def cohort(prefix: str, stamp: int) -> list[dict[str, object]]:
        return [
            {
                "unit": f"{prefix}{i}",
                "at_ms": stamp,
                "context": "day",
                "node": node,
                "propensity": 0.5,
                "arm": "chosen" if i % 2 else "reference",
                "value": i % 2,
            }
            for i in range(4)
        ]

    training = append(execution, 10, "observe", rows=cohort("a", 9))
    frozen = append(training, 11, "freeze")
    for invalid in (
        cohort("a", 12),
        cohort("b", 10),
        cohort("b", 11),
        cohort("b", 14),
    ):
        with pytest.raises(ValueError):
            append(frozen, 13, "observe", rows=invalid)
    tested = append(frozen, 13, "observe", rows=cohort("b", 12))
    assert tested.learning == training.evaluation
    assert tested.evaluation and tested.evaluation.count == 4
    assert tested.evaluation.review == "improved"
    assert tested.evaluation.brier_gain is None
    assert all(f.probability is None for f in tested.forecasts)
    with pytest.raises(ValueError):
        append(tested, 16, "observe", rows=cohort("c", 15))
    with pytest.raises(ValueError):
        append(tested, 17, "freeze")


def test_only_the_terminal_causal_writer_can_attribute_a_mechanism() -> None:
    class Response(Linear):
        contract = Linear.contract.model_copy(
            update={"name": "response", "semantics": "causal_intervention"}
        )

    class ExtendedProcess(ObjectCentricProcess):
        def scenario_methods(self) -> tuple[Simulator, ...]:
            return (Response(),)

    model = ExtendedProcess()
    job = _process()
    evidence = execute(model, job.plan, job.snapshot)
    plan = _experiment()
    plan["target"] = {"variable": "balance", "op": "le", "threshold": -2}
    response = {
        "id": "response",
        "method": "response",
        "version": "1",
        "inputs": {"x": "factor"},
        "outputs": {"result": "balance"},
        "options": {"weights": {"x": 1}},
    }
    overwrite = {**response, "id": "simulation", "method": "linear"}
    for stages, source in (
        ([response], "mechanism"),
        ([response, overwrite], "sensitivity"),
    ):
        result = run_scenario(
            {**plan, "stages": stages},
            None,
            None,
            model,
            job,
            evidence,
            ("tenant", "v1"),
            Event(),
        )
        assert [
            o.source
            for o in result.opportunities
            if o.source in {"sensitivity", "mechanism"}
        ] == [source]


def test_solver_is_bound_to_estimator_and_search_contract() -> None:
    class Descending:
        contract = SolverContract(
            name="reverse",
            version="2",
            classes=("finite",),
            capabilities=("discrete",),
            requirements=("one_dimension",),
            guarantees=("unique",),
        )

        def supports(self, problem: Problem, stochastic: bool) -> bool:
            return len(problem.decisions) == 1

        def propose(
            self, problem: Problem, progress: Progress, limit: int
        ) -> tuple[int, ...]:
            return tuple(
                i
                for i in reversed(range(problem.cardinality))
                if i not in progress.seen
            )[:limit]

    class Extension(ObjectCentricProcess):
        def optimization_solvers(self) -> tuple[Solver, ...]:
            return (Descending(),)

    model = Extension()
    job = _process()
    evidence = execute(model, job.plan, job.snapshot)
    plan = _experiment()
    plan["optimization"] = {
        "version": 1,
        "solver": "reverse",
        "solver_version": "2",
        "evaluations": 1,
        "batch": 1,
        "validation": 8,
        "decisions": [
            {"name": "shift", "variable": "factor", "values": [-2, -1, 0]}
        ],
        "objectives": [
            {
                "name": "limit",
                "direction": "min",
                "measure": {"metric": "balance"},
            }
        ],
    }
    result = run_scenario(
        plan, None, None, model, job, evidence, ("tenant", "v2"), Event()
    )
    search = result.optimization
    assert search and search.solver == Descending.contract
    assert search.candidates[0].ordinal == 2 and not search.exhaustive
    with pytest.raises(ValueError):
        run_scenario(
            plan,
            None,
            None,
            ObjectCentricProcess(),
            job,
            evidence,
            ("tenant", "v2"),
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
