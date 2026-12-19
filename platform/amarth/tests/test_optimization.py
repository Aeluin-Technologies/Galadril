"""Check bounded search against independent finite and sampling oracles."""

from pathlib import Path
from statistics import median
from time import perf_counter_ns

import pytest
from amarth.optimization_contract import Problem, Progress
from amarth.optimization_solvers import Enumeration
from amarth.scenario import simulate
from amarth.scenario_contract import Data, Plan, Result, Scope

PIN = "a" * 64
NODE = "b" * 32


def study(
    *,
    noise: float = 0,
    repetitions: int = 1,
    horizon: int = 1,
    levels: tuple[int, ...] = (0,),
    **overrides: object,
) -> Plan:
    """A two-resource allocation whose production is exactly 3x+2y."""
    return Plan.model_validate(
        {
            "version": 1,
            "seed": 32,
            "horizon": horizon,
            "levels": levels,
            "workers": 2,
            "budget": 8192,
            "replications": repetitions,
            "variables": [
                {"name": n, "value": 0, "min": 0, "max": 4, "mutable": True}
                for n in ("x", "y")
            ]
            + [{"name": "output", "value": 0}],
            "stages": [
                {
                    "id": "produce",
                    "method": "linear",
                    "version": "1",
                    "inputs": {"x": "x", "y": "y"},
                    "outputs": {"result": "output"},
                    "options": {"weights": {"x": 3, "y": 2}, "noise": noise},
                }
            ],
            "observe": ["output"],
            "variants": [
                {"name": "pilot", "changes": [{"variable": "x", "value": 1}]}
            ],
            "optimization": {
                "version": 1,
                "decisions": [
                    {
                        "name": n,
                        "variable": n,
                        "values": list(range(5)),
                        "costs": list(range(5)),
                    }
                    for n in ("x", "y")
                ],
                "objectives": [
                    {
                        "name": "benefit",
                        "measure": {"metric": "output"},
                        "direction": "max",
                    }
                ],
                "cost_limit": 5,
                "evaluations": 25,
                **overrides,
            },
        }
    )


def scope() -> Scope:
    return Scope(
        NODE, 0, Data({}, {"x": 0.0, "y": 0.0, "output": 0.0}, 1, node=NODE)
    )


def test_proof_covers_every_assignment_and_skips_unaffordable_trials() -> None:
    result = simulate(study(), (scope(),), PIN)
    search = result.optimization
    assert search and search.status == "optimal" and search.exhaustive
    assert search.evaluated == 25 and search.work == 19
    assert sorted(i for r in search.rounds for i in r.ordinals) == list(
        range(25)
    )
    best = next(c for c in search.candidates if c.id == search.selected)
    assert best.values == {"x": 4, "y": 1} and best.gain == 14
    assert search.frontier == (best.id,)
    assert len(result.tables["scenario_solutions"]) == 19


def test_budgeted_continuation_is_exact_across_workers_and_wire() -> None:
    plan = study(evaluations=7, batch=3, solver="adaptive")
    result = simulate(plan, (scope(),), PIN)
    for count in (7, 14, 21, 25):
        search = result.optimization
        assert search and search.evaluated == count
        assert search.exhaustive == (count == 25)
        assert search.status == ("optimal" if count == 25 else "approximate")
        assert len({i for r in search.rounds for i in r.ordinals}) == count
        restored = Result.model_validate_json(result.model_dump_json())
        result = simulate(plan, (scope(),), PIN, prior=restored)
        assert result.optimization and result.optimization.reused == count
    assert result.optimization and result.optimization.work == 0
    assert max(c.utility for c in result.optimization.candidates) == 14
    invalid = result.model_copy(
        update={
            "optimization": result.optimization.model_copy(
                update={"proof": "f" * 64}
            )
        }
    )
    with pytest.raises(ValueError, match="checkpoint mismatch"):
        simulate(plan, (scope(),), PIN, prior=invalid)
    constrained = Plan.model_validate({**plan.model_dump(), "budget": 5})
    limited = simulate(constrained, (scope(),), PIN).optimization
    assert limited and limited.work <= 3 and not limited.exhaustive
    with pytest.raises(ValueError, match="budget exceeded"):
        simulate(
            Plan.model_validate({**plan.model_dump(), "budget": 2}),
            (scope(),),
            PIN,
        )


def test_dominance_matches_independent_profit_oracle() -> None:
    benefit = {
        "name": "yielded",
        "measure": {"metric": "output"},
        "direction": "max",
    }
    expense = {
        "name": "paid",
        "measure": {"metric": "cost"},
        "direction": "min",
    }
    for cap in range(9):
        for solver in ("enumerate", "adaptive"):
            plan = study(
                cost_limit=cap, solver=solver, objectives=[benefit, expense]
            )
            report = simulate(plan, (scope(),), PIN).optimization
            assert report and report.exhaustive and report.status == "pareto"
            expected = {
                (cost, 3 * min(4, cost) + 2 * max(0, cost - 4))
                for cost in range(cap + 1)
            }
            actual = {
                (c.cost, c.objectives["yielded"])
                for c in report.candidates
                if c.id in report.frontier
            }
            assert actual == expected


def test_indeterminacy_is_distinct_from_infeasibility_and_utility() -> None:
    limit = {
        "name": "capacity",
        "op": "ge",
        "threshold": 15,
        "measure": {"metric": "output"},
    }
    for size in (2, 25):
        outcome = simulate(
            study(evaluations=size, constraints=[limit]), (scope(),), PIN
        ).optimization
        assert outcome and not outcome.selected and not outcome.frontier
        assert all(c.violations == ("capacity",) for c in outcome.candidates)
        assert outcome.status == (
            "infeasible" if size == 25 else "indeterminate"
        )
    closest = simulate(
        study(
            objectives=[
                {
                    "name": "distance",
                    "measure": {"metric": "output"},
                    "direction": "min",
                    "target": 7,
                }
            ]
        ),
        (scope(),),
        PIN,
    ).optimization
    assert closest and closest.selected
    assert (
        next(c.utility for c in closest.candidates if c.id == closest.selected)
        == 0
    )


@pytest.mark.parametrize("as_constraint", [False, True])
def test_registration_uses_only_matching_independent_success_draws(
    as_constraint: bool,
) -> None:
    from amarth.decision_memory import advance

    hit = {
        "metric": "output",
        "statistic": "success",
        "success": {"op": "ge", "threshold": 0},
    }
    objectives: list[dict[str, object]] = [
        {"name": "output", "measure": {"metric": "output"}, "direction": "max"}
    ]
    constraints: list[dict[str, object]] = []
    if as_constraint:
        constraints.append(
            {"name": "rate", "measure": hit, "op": "ge", "threshold": 0}
        )
    else:
        objectives.append({"name": "rate", "measure": hit, "direction": "max"})
    report = simulate(
        study(
            noise=1,
            repetitions=16,
            validation=64,
            evaluations=1,
            batch=1,
            objectives=objectives,
            constraints=constraints,
        ),
        (scope(),),
        PIN,
    )
    search = report.optimization
    assert search and search.validation and search.validation_baseline

    def rates(threshold: float, objective: str) -> dict[str, float | None]:
        event = {
            "version": 1,
            "kind": "register",
            "protocol": {
                "indicator": "output",
                "nodes": [NODE],
                "population": "jobs",
                "objective": objective,
                "threshold": threshold,
                "horizon_ms": 100,
                "grace_ms": 10,
                "cost_weight": 0,
                "design": "observational",
                "assumptions": [],
                "method": "paired_policy",
                "method_version": "1",
            },
        }
        memory = advance(
            report,
            None,
            event,
            parent=PIN,
            request_id="11000000-0000-4000-8000-000000000001",
            at_ms=5,
        )
        return {f.candidate: f.probability for f in memory.forecasts}

    winner = search.validation
    draws = winner.constraints if as_constraint else winner.success
    search_draws = (
        search.candidates[0].constraints
        if as_constraint
        else search.candidates[0].success
    )
    assert draws["rate"] != search_draws["rate"]
    assert rates(0, "max") == {
        winner.id: draws["rate"],
        "reference": draws["rate"],
    }
    assert set(rates(0, "min").values()) == {None}
    assert set(rates(1, "max").values()) == {None}


def test_fresh_validation_has_independent_noise_and_never_reranks() -> None:
    with pytest.raises(ValueError, match="Independent validation"):
        simulate(study(noise=2), (scope(),), PIN)
    plan = study(noise=1, repetitions=16, validation=64, evaluations=1, batch=1)
    report = simulate(plan, (scope(),), PIN)
    search = report.optimization
    assert search and search.validation and search.validation_baseline
    assert (
        search.stochastic
        and search.status == "approximate"
        and search.work == 144
    )
    assert search.validation_start >= plan.replications
    assert search.validation.uncertainty["benefit"] > 0
    assert search.validation.objectives != search.candidates[0].objectives
    assert search.validation.gain == 0
    observed = search.candidates[0].objectives["benefit"]
    holdout = search.validation.objectives["benefit"]
    condition = {
        "name": "safe",
        "measure": {"metric": "output"},
        "op": "le" if observed < holdout else "ge",
        "threshold": (observed + holdout) / 2,
    }
    guarded = study(
        noise=1,
        repetitions=16,
        validation=64,
        evaluations=1,
        batch=1,
        constraints=[condition],
    )
    rejected = simulate(guarded, (scope(),), PIN).optimization
    assert rejected and rejected.validation and not rejected.validation.feasible
    assert (
        rejected.frontier
        and not rejected.selected
        and rejected.status == "indeterminate"
    )
    assert rejected.validation.violations == ("safe",)


def test_contextual_transfer_and_empirical_worst_case() -> None:
    other = "c" * 32
    program = study(
        horizon=2,
        levels=(0, 1),
        decisions=[
            {
                "name": "local",
                "variable": "x",
                "values": [0, 1, 2],
                "node": NODE,
                "until": 1,
            },
            {
                "name": "later",
                "variable": "x",
                "values": [1, 2],
                "node": other,
                "at": 2,
                "when": {"variable": "output", "op": "ge", "threshold": 0},
            },
        ],
        objectives=[
            {
                "name": "worst",
                "direction": "max",
                "measure": {
                    "metric": "output",
                    "level": 1,
                    "aggregate": "min",
                    "statistic": "min",
                },
            }
        ],
    )
    plan = Plan.model_validate(
        {
            **program.model_dump(),
            "links": [
                {
                    "source": NODE,
                    "target": other,
                    "variable": "output",
                    "into": "y",
                    "weight": 0.5,
                }
            ],
        }
    )
    nodes = tuple(
        Scope(key, depth, Data({}, scope().data.values, 2, node=key))
        for depth, key in enumerate((NODE, other))
    )
    report = simulate(plan, nodes, PIN).optimization
    assert report and report.status == "optimal" and report.selected
    best = next(c for c in report.candidates if c.id == report.selected)
    assert best.values == {"local": 2, "later": 2}
    assert [o.value for o in best.outcomes] == [0, 12]
    assert best.utility == 12


@pytest.mark.parametrize(
    "overrides",
    [
        {"solver": "untrusted"},
        {"decisions": [{"name": "x", "variable": "x", "values": [0, 1, 5]}]},
        {"decisions": [{"name": "x", "variable": "x", "values": [0, 1, 1]}]},
        {
            "decisions": [
                {"name": "x", "variable": "x", "values": [0, 1], "costs": [2]}
            ]
        },
        {"decisions": [{"name": "x", "variable": "output", "values": [0]}]},
        {
            "decisions": [
                {"name": "x", "variable": "x", "values": [1], "node": "c" * 32}
            ]
        },
        {
            "constraints": [
                {
                    "name": "unknown",
                    "op": "ge",
                    "threshold": 0,
                    "measure": {"metric": "x"},
                }
            ]
        },
        {"validation": True},
        {"cost_limit": -1},
    ],
)
def test_unbound_problem_is_never_optimized(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        base = study()
        assert base.optimization
        invalid = Plan.model_validate(
            {
                **base.model_dump(),
                "optimization": {**base.optimization.model_dump(), **overrides},
            }
        )
        simulate(invalid, (scope(),), PIN)


def test_optimization_cost_measurement() -> None:
    plan = study(noise=1, repetitions=32, validation=128, solver="adaptive")
    first = simulate(plan, (scope(),), PIN)
    for reuse in (False, True):
        durations: list[float] = []
        result = first
        for _ in range(31):
            start = perf_counter_ns()
            result = simulate(
                plan, (scope(),), PIN, prior=first if reuse else None
            )
            durations.append((perf_counter_ns() - start) / 1_000_000)
            assert result.optimization and first.optimization
            assert (
                result.optimization.candidates == first.optimization.candidates
            )
        print(
            "optimization benchmark",
            reuse,
            "median_ms",
            median(durations),
            "p95_ms",
            sorted(durations)[29],
            "max_ms",
            max(durations),
            "samples",
            len(durations),
            "bytes",
            len(result.model_dump_json()),
        )


@pytest.mark.parametrize(
    ("costs", "ceiling", "admitted"),
    [((0.1, 0.2), 0.3, True), ((1.0, 1e-17), 1.0, False)],
)
def test_cost_cap_is_exact_on_wire_decimals(
    costs: tuple[float, float], ceiling: float, admitted: bool
) -> None:
    plan = study(
        decisions=[
            {
                "name": variable,
                "variable": variable,
                "values": [1],
                "costs": [cost],
            }
            for variable, cost in zip(("x", "y"), costs, strict=True)
        ],
        cost_limit=ceiling,
    )
    result = simulate(plan, (scope(),), PIN)
    search = result.optimization
    assert search and search.exhaustive
    assert bool(search.selected) == admitted
    assert search.work == int(admitted)
    assert ("scenario_solutions" in result.tables) == admitted
    assert search.rounds[0].rejected == (() if admitted else (0,))


@pytest.mark.parametrize(
    "wave", [(), (0, 0), (-1,), (25,), (True,), (1, 2, 3, 4, 5)]
)
def test_invalid_solver_output_cannot_earn_a_proof(
    wave: tuple[int, ...],
) -> None:
    class Invalid(Enumeration):
        contract = Enumeration.contract.model_copy(update={"name": "invalid"})

        def propose(
            self, problem: Problem, progress: Progress, limit: int
        ) -> tuple[int, ...]:
            return wave

    with pytest.raises(ValueError, match="Invalid solver batch"):
        simulate(study(solver="invalid"), (scope(),), PIN, solvers=(Invalid(),))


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
