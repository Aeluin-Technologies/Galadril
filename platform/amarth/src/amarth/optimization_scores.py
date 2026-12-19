"""Non-compensatory feasibility, paired utility, empirical risk and dominance."""

from collections.abc import Mapping, Sequence
from fractions import Fraction
from math import fsum, sqrt
from statistics import fmean, stdev

from amarth.optimization_contract import (
    Candidate,
    Measure,
    Outcome,
    Problem,
    Score,
)
from amarth.scenario_contract import Plan, Scope, Table
from amarth.scenario_summary import SampleKey

type Samples = Mapping[SampleKey, Sequence[float]]


def _reduce(operation: str, values: Sequence[float]) -> float:
    if operation == "max":
        return max(values)
    if operation == "min":
        return min(values)
    return fmean(values)


def _measure(
    m: Measure,
    arm: str,
    cost: Fraction,
    scopes: tuple[Scope, ...],
    samples: Samples,
    horizon: int,
) -> tuple[float, float | None]:
    if m.metric == "cost":
        return (
            float(m.success.accepts_cost(cost)) if m.success else float(cost)
        ), None
    else:
        columns = [
            samples[arm, "", s.node, m.metric, m.tick or horizon]
            for s in scopes
            if (m.node is None or s.node == m.node)
            and (m.level is None or s.depth == m.level)
        ]
        if not columns:
            raise ValueError("Unknown optimization scope")
        draws = [
            _reduce(m.aggregate, row) for row in zip(*columns, strict=True)
        ]
    if m.success:
        draws = [float(m.success.accepts(v)) for v in draws]
    error = None
    if len(draws) > 1 and m.statistic in ("mean", "success"):
        error = stdev(draws) / sqrt(len(draws))
    return _reduce(m.statistic, draws), error


def score(
    problem: Problem,
    plan: Plan,
    scopes: tuple[Scope, ...],
    samples: Samples,
    arm: str,
    cost: Fraction,
) -> Score:
    """Evaluate every constraint even for an obviously infeasible candidate."""
    outcomes = tuple(
        Outcome(
            node=s.node,
            depth=s.depth,
            metric=metric,
            value=fmean(samples[arm, "", s.node, metric, plan.horizon]),
        )
        for s in scopes
        for metric in plan.observe
    )
    objectives: dict[str, float] = {}
    uncertainty: dict[str, float] = {}
    success: dict[str, float] = {}
    for objective in problem.objectives:
        value, error = _measure(
            objective.measure, arm, cost, scopes, samples, plan.horizon
        )
        if error is not None:
            uncertainty[objective.name] = error
        if objective.measure.success:
            success[objective.name] = value
        objectives[objective.name] = (
            value if objective.target is None else abs(value - objective.target)
        )
    constraints = {
        c.name: _measure(c.measure, arm, cost, scopes, samples, plan.horizon)[0]
        for c in problem.constraints
    }
    violations = tuple(
        c.name
        for c in problem.constraints
        if not (
            c.accepts_cost(cost)
            if c.measure.metric == "cost" and not c.measure.success
            else c.accepts(constraints[c.name])
        )
    )
    utility = fsum(
        o.weight * o.orient(objectives[o.name]) for o in problem.objectives
    )
    return Score(
        cost=float(cost),
        utility=utility,
        objectives=objectives,
        constraints=constraints,
        violations=violations,
        feasible=not violations,
        uncertainty=uncertainty,
        success=success,
        outcomes=outcomes,
    )


def frontier(
    problem: Problem, candidates: Sequence[Candidate]
) -> tuple[Candidate, ...]:
    """Retain ties. A strict improvement on at least one axis is required."""
    admissible = [c for c in candidates if c.feasible]
    vectors = {
        c.id: tuple(o.orient(c.objectives[o.name]) for o in problem.objectives)
        for c in admissible
    }

    def dominated(candidate: Candidate) -> bool:
        point = vectors[candidate.id]
        return any(
            other != point
            and all(x >= y for x, y in zip(other, point, strict=True))
            for other in vectors.values()
        )

    return tuple(c for c in admissible if not dominated(c))


def projection(
    candidates: tuple[Candidate, ...],
    boundary: tuple[str, ...],
    selected: str | None,
) -> Table:
    """Project only the signed search cohort for the existing simulated-table reader."""
    return [
        {
            "scenario": c.id,
            "cost": c.cost,
            "utility": c.utility,
            "feasible": int(c.feasible),
            "frontier": int(c.id in boundary),
            "selected": int(c.id == selected),
            "ordinal": c.ordinal,
            **{
                "objective_" + name: value
                for name, value in c.objectives.items()
            },
            **{"decision_" + name: value for name, value in c.values.items()},
        }
        for c in candidates
    ]
