"""Bounded causal search and evaluation over an admitted observation window."""

from __future__ import annotations

from hashlib import sha256
from itertools import combinations

import pandas as pd

from amarth.causal.alignment import aligned, grid
from amarth.causal.search import SEARCH, association, discover, object_search
from amarth.experiment import (
    Investigation,
    Method,
    Record,
    Report,
    ScientificMethod,
    Scope,
)
from amarth.observations import ObservationWindow
from amarth.structural import AdditiveModel, ConditionalEffect

__all__ = ["Investigation", "Report", "investigate"]


def _compare(
    scope: Scope, findings: list[Record], cohorts: dict[str, pd.Index]
) -> list[Record]:
    totals = [
        r for r in findings if r.kind == "total" and r.status == "estimated"
    ]
    comparisons: list[Record] = []
    for left, right in combinations(totals, 2):
        if left.value is None or right.value is None:
            continue
        if not cohorts[left.graph].equals(cohorts[right.graph]):
            comparisons.append(
                scope.record(
                    SEARCH,
                    "comparison",
                    "abstained",
                    "different_cohorts",
                    source=left.graph,
                    target=right.graph,
                    samples=0,
                    lag=0,
                )
            )
            continue
        separated = (
            left.upper is not None
            and right.lower is not None
            and left.upper < right.lower
        ) or (
            right.upper is not None
            and left.lower is not None
            and right.upper < left.lower
        )
        comparisons.append(
            scope.record(
                SEARCH,
                "comparison",
                "contradicted" if separated else "evaluated",
                "contrast_difference_disjoint_intervals"
                if separated
                else "contrast_difference",
                source=left.graph,
                lag=0,
                target=right.graph,
                value=left.value - right.value,
                samples=min(left.samples, right.samples),
            )
        )
    return comparisons


def _evaluate(
    scope: Scope, methods: tuple[ScientificMethod, ...]
) -> list[Record]:
    plan = scope.plan
    findings: list[Record] = []
    cohorts: dict[str, pd.Index] = {}
    for graph in plan.graphs:
        names = sorted(
            graph.nodes.difference(graph.latent)
            | {plan.treatment, plan.outcome}
        )
        frame = scope.frame.loc[:, names].dropna()
        cohorts[graph.name] = frame.index
        candidate = Scope(plan, scope.scale, frame, graph)
        for edge in graph.edges:
            findings.append(
                candidate.record(
                    SEARCH,
                    "hypothesis",
                    graph.status,
                    ",".join(graph.assumptions),
                    source=edge.source,
                    target=edge.target,
                )
            )
        if graph.status == "invalidated":
            continue
        for method in methods:
            contract = method.contract
            if len(frame) < contract.minimum_samples:
                findings.append(
                    candidate.record(
                        contract,
                        "identification",
                        "abstained",
                        "insufficient_samples",
                    )
                )
                continue
            if not set(contract.assumptions).issubset(graph.assumptions):
                findings.append(
                    candidate.record(
                        contract,
                        "identification",
                        "abstained",
                        "missing_assumptions",
                    )
                )
                continue
            for record in method.evaluate(candidate):
                if (
                    record.method != contract.name
                    or record.graph != graph.name
                    or record.scale != scope.scale
                    or record.samples > len(frame)
                    or (
                        record.kind != "identification"
                        and record.kind not in contract.capabilities
                    )
                ):
                    raise ValueError("Method violated its declared scope")
                findings.append(record)
    findings.extend(_compare(scope, findings, cohorts))
    return findings


def configured_methods(plan: Investigation) -> tuple[ScientificMethod, ...]:
    """Bind the native scientific implementations without loading names from untrusted input."""
    return (
        (AdditiveModel(),) if plan.modifier is None else (ConditionalEffect(),)
    )


def method_identity(plan: Investigation) -> tuple[Method, ...]:
    """Bind the selected adapters, including search, before cache admission."""
    return (SEARCH, *(engine.contract for engine in configured_methods(plan)))


def investigate(
    plan: Investigation,
    window: ObservationWindow,
    *,
    methods: tuple[ScientificMethod, ...] | None = None,
) -> Report:
    """Run bounded discovery and test only explicitly hypothesized mechanisms."""
    engines = configured_methods(plan) if methods is None else methods
    if not engines or len({engine.contract.name for engine in engines}) != len(
        engines
    ):
        raise ValueError("Invalid scientific composition")
    records: list[Record] = []
    digest = sha256()
    for scale in plan.scales:
        data = grid(plan, window, scale)
        digest.update(data.index.to_numpy(dtype="<i8").tobytes())
        digest.update(data.to_numpy(dtype="<f8").tobytes())
        scope = Scope(plan, scale, aligned(plan, data))
        candidates = association(scope)
        records.append(
            scope.record(
                SEARCH,
                "scope",
                "evaluated",
                "ranked_candidates",
                value=float(len(candidates)),
            )
        )
        records.extend(candidates)
        records.extend(object_search(scope, window))
        records.extend(discover(Scope(plan, scale, data)))
        if not plan.graphs:
            records.append(
                scope.record(
                    SEARCH,
                    "identification",
                    "abstained",
                    "no_structural_assumptions",
                )
            )
        records.extend(_evaluate(scope, engines))
    return Report(
        plan=plan,
        methods=(SEARCH, *(m.contract for m in engines)),
        evidence=digest.hexdigest(),
        bucket_seconds=window.bucket.total_seconds(),
        records=tuple(records),
    )
