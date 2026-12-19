"""Translate admitted partition and paired simulation evidence into reviewable problems."""

from collections.abc import Iterator
from math import prod

from amarth.optimization_contract import Decision, Opportunity, Problem
from amarth.scenario_contract import Method, Plan, Scope, Table
from galadril_inference.partition.contracts import Report


def _dependencies(plan: Plan, metrics: set[str]) -> set[str]:
    """Conservative upstream closure including recurrent and cross-node effects."""
    needed = metrics.copy()
    while True:
        size = len(needed)
        for stage in reversed(plan.stages):
            if needed.intersection(stage.outputs.values()):
                needed.update(stage.inputs.values())
        for link in plan.links:
            if link.into in needed:
                needed.add(link.variable)
        if size == len(needed):
            return needed


def _levers(plan: Plan, needed: set[str]) -> tuple[str, ...]:
    if plan.optimization:
        return tuple(
            dict.fromkeys(d.variable for d in plan.optimization.decisions)
        )
    return tuple(
        v.name
        for v in plan.variables
        if v.mutable and v.name in needed and v.min != v.max
    )


def _domain(plan: Plan, levers: tuple[str, ...]) -> tuple[Decision, ...]:
    """Start with approved bounds and the current constant when available."""
    decisions: list[Decision] = []
    variables = {var.name: var for var in plan.variables}
    for name in levers[:8]:
        var = variables[name]
        if var.min is None or var.max is None:
            continue
        levels = {var.min, var.max}
        if var.value is not None:
            levels.add(var.value)
        decisions.append(
            Decision.model_validate(
                {
                    "name": var.name,
                    "variable": var.name,
                    "values": sorted(levels),
                }
            )
        )
    return tuple(decisions)


def _relative(value: float, limit: float) -> float:
    scale = max(1.0, abs(value), abs(limit))
    return abs(value / scale - limit / scale)


def _signals(
    plan: Plan,
    report: Report,
    scopes: tuple[Scope, ...],
    methods: tuple[Method, ...],
    tables: dict[str, Table],
    metrics: set[str],
) -> Iterator[Opportunity]:
    needed = _dependencies(plan, metrics)
    levers = _levers(plan, needed)
    if not levers:
        return
    selected = {s.node: s.depth for s in scopes}

    def signal(
        node: str, source: str, metric: str, value: float, priority: float
    ) -> Opportunity:
        return Opportunity(
            node=node,
            depth=selected[node],
            source=source,
            metric=metric,
            value=value,
            priority=priority,
            levers=levers,
        )

    if report.discovery:
        for finding in report.discovery.findings:
            if finding.active and finding.node in selected:
                yield signal(
                    finding.node,
                    "discovery",
                    "value",
                    finding.value,
                    _relative(finding.value, finding.threshold),
                )
    for var in plan.variables:
        if var.metric and var.name in needed:
            for scope in scopes:
                value = scope.data.values[var.name]
                yield signal(scope.node, "diagnostic", var.name, value, 0.0)

    yield from _responses(plan, methods, tables, metrics, levers)
    for row in tables.get("scenario_risk", []):
        if row["scenario"] == "reference" and row["risk"]:
            risk = float(row["risk"])
            yield signal(
                str(row["node"]), "risk", str(row["metric"]), risk, risk
            )
    for row in tables["scenario_outcomes"]:
        metric = str(row["metric"])
        if row["scenario"] != "reference" or metric not in metrics:
            continue
        value = float(row["mean"])
        target = plan.target
        if (
            target
            and target.variable == metric
            and not target.holds({metric: value})
        ):
            yield signal(
                str(row["node"]),
                "target",
                metric,
                value,
                _relative(value, target.threshold),
            )
        elif plan.optimization:
            yield signal(str(row["node"]), "policy", metric, value, 0.0)


def _responses(
    plan: Plan,
    methods: tuple[Method, ...],
    tables: dict[str, Table],
    metrics: set[str],
    levers: tuple[str, ...],
) -> Iterator[Opportunity]:
    writers = {
        output: (stage, method)
        for stage, method in zip(plan.stages, methods, strict=True)
        for output in stage.outputs.values()
    }
    for row in tables.get("scenario_sensitivity", []):
        metric = str(row["metric"])
        control = str(row["variable"])
        effect = float(row["effect"])
        if metric in metrics and control in levers and effect:
            writer = writers.get(metric)
            direct = (
                writer
                and writer[1].semantics == "causal_intervention"
                and control in writer[0].inputs.values()
            )
            yield Opportunity(
                node=str(row["node"]),
                depth=int(row["depth"]),
                source="mechanism" if direct else "sensitivity",
                metric=metric,
                value=effect,
                priority=_relative(effect, 0.0),
                levers=(control,),
            )


def identify(
    plan: Plan,
    report: Report,
    scopes: tuple[Scope, ...],
    methods: tuple[Method, ...],
    tables: dict[str, Table],
) -> tuple[tuple[Opportunity, ...], Problem | None]:
    """Require a declared preference before suggesting a search, never execute a draft."""
    metrics = {plan.target.variable} if plan.target else set[str]()
    if plan.optimization:
        metrics.update(o.measure.metric for o in plan.optimization.objectives)
        metrics.update(c.measure.metric for c in plan.optimization.constraints)
    if not metrics:
        return (), None
    signals = list(_signals(plan, report, scopes, methods, tables, metrics))
    ranked = sorted(
        signals,
        key=lambda s: (
            s.source not in ("risk", "target"),
            -s.priority,
            s.node,
            s.metric,
            s.source,
        ),
    )
    opportunities = tuple(ranked[:32])
    target = plan.target
    if plan.optimization or not target or "cost" in plan.observe:
        return opportunities, None
    need = next((s for s in ranked if s.source in ("target", "risk")), None)
    if not need:
        return (), None
    # Prioritize controls with measured effects in the affected scope. A
    # nonzero effect does not determine the direction of a recommendation.
    measured = (
        lever
        for signal in ranked
        if signal.node == need.node
        and signal.source in ("sensitivity", "mechanism")
        for lever in signal.levers
    )
    decisions = _domain(plan, tuple(dict.fromkeys((*measured, *need.levers))))
    count = prod(len(d.values) for d in decisions)
    problem = Problem.model_validate(
        {
            "version": 1,
            "decisions": decisions,
            "objectives": [
                {
                    "name": "attainment",
                    "measure": {
                        "metric": target.variable,
                        "aggregate": "max" if target.op == "le" else "min",
                        "statistic": "success",
                        "success": {
                            "op": target.op,
                            "threshold": target.threshold,
                        },
                    },
                    "direction": "max",
                }
            ],
            "solver": "adaptive" if count > 16 else "enumerate",
            "evaluations": min(16, count),
            "batch": min(4, count),
            "validation": max(16, plan.replications),
        }
    )
    return opportunities, problem
