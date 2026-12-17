"""Bounded descriptive summaries of paired trials. No identification by aggregation."""

from collections.abc import Mapping, Sequence
from math import fsum
from statistics import fmean

from amarth.scenario_contract import Cell, Method, Plan, Scope, Table

type SampleKey = tuple[str, str, str, str, int]
type Series = Mapping[SampleKey, list[float]]


def _quantile(values: Sequence[float], probability: float) -> float:
    index = probability * (len(values) - 1)
    left = int(index)
    return values[left] + (
        values[min(left + 1, len(values) - 1)] - values[left]
    ) * (index - left)


def _histogram(values: list[float], identity: dict[str, Cell]) -> Table:
    low, high = values[0], values[-1]
    bins = min(10, len(values)) if high > low else 1
    step = (high - low) / bins
    counts = [0] * bins
    for value in values:
        counts[min(bins - 1, int((value - low) / step)) if step else 0] += 1
    return [
        {
            **identity,
            "lower": low + i * step,
            "upper": low + (i + 1) * step if i + 1 < bins else high,
            "count": count,
        }
        for i, count in enumerate(counts)
        if count
    ]


def _terminal(
    plan: Plan,
    identity: dict[str, Cell],
    values: list[float],
    semantics: str,
    stochastic: bool,
    baseline: float | None,
    tables: dict[str, Table],
) -> float:
    mean = fmean(values)
    tables.setdefault("scenario_outcomes", []).append(
        {
            **identity,
            "mean": mean,
            "p05": _quantile(values, 0.05),
            "p50": _quantile(values, 0.5),
            "p95": _quantile(values, 0.95),
            "samples": len(values),
            "delta": mean - baseline if baseline is not None else 0.0,
            "semantics": semantics,
        }
    )
    tables.setdefault("scenario_distribution", []).extend(
        _histogram(values, identity)
    )
    target = plan.target
    if (
        target
        and target.variable == identity["metric"]
        and stochastic
        and semantics == "simulated"
        and values[0] != values[-1]
    ):
        probability = fsum(
            target.holds({target.variable: v}) for v in values
        ) / len(values)
        tables.setdefault("scenario_risk", []).append(
            {
                **identity,
                "op": target.op,
                "threshold": target.threshold,
                "probability": probability,
                "risk": 1 - probability,
            }
        )
    return mean


def summarize(
    plan: Plan,
    scopes: tuple[Scope, ...],
    methods: tuple[Method, ...],
    samples: Series,
    reused: Mapping[str, dict[str, Table]],
) -> dict[str, Table]:
    """Report differences on matching nodes and leave-one-control-out sensitivity."""
    meanings = {
        name: m.semantics
        for stage, m in zip(plan.stages, methods, strict=True)
        for name in stage.outputs.values()
    }
    stochastic = any(v.spread for v in plan.variables) or any(
        m.stochastic for m in methods
    )
    tables: dict[str, Table] = {}
    baseline: dict[tuple[str, str], float] = {}
    variants = {v.name: v for v in plan.variants}
    for arm in ("reference", *variants):
        if arm in reused:
            for name, rows in reused[arm].items():
                tables.setdefault(name, []).extend(rows)
            if arm == "reference":
                for row in reused[arm]["scenario_outcomes"]:
                    baseline[str(row["node"]), str(row["metric"])] = float(
                        row["mean"]
                    )
            continue

        for scope in scopes:
            for metric in plan.observe:
                identity: dict[str, Cell] = {
                    "scenario": arm,
                    "node": scope.node,
                    "depth": scope.depth,
                    "metric": metric,
                }
                for tick in range(1, plan.horizon + 1):
                    values = sorted(samples[arm, "", scope.node, metric, tick])
                    tables.setdefault("scenario_trajectory", []).append(
                        {
                            **identity,
                            "tick": tick,
                            "mean": fmean(values),
                            "p05": _quantile(values, 0.05),
                            "p95": _quantile(values, 0.95),
                        }
                    )
                key = scope.node, metric
                values = sorted(samples[arm, "", *key, plan.horizon])
                mean = _terminal(
                    plan,
                    identity,
                    values,
                    meanings.get(metric, "simulated"),
                    stochastic,
                    baseline.get(key),
                    tables,
                )
                if arm == "reference":
                    baseline[key] = mean
                    continue
                controls = sorted({c.variable for c in variants[arm].changes})
                for control in controls:
                    without = (
                        baseline[key]
                        if len(controls) == 1
                        else fmean(samples[arm, control, *key, plan.horizon])
                    )
                    tables.setdefault("scenario_sensitivity", []).append(
                        {
                            **identity,
                            "variable": control,
                            "effect": mean - without,
                        }
                    )
    if any(len(rows) > 512 for rows in tables.values()):
        raise ValueError("Scenario projection too large")
    return tables
