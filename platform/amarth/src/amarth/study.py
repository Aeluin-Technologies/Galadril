"""Bounded causal search and evaluation over an admitted observation window."""

from __future__ import annotations

from hashlib import sha256
from itertools import combinations

import pandas as pd

from amarth.causal.alignment import aligned, grid
from amarth.causal.search import SEARCH, association, discover, object_search
from amarth.dossier import Basis, Cohort, assemble, source_digest
from amarth.experiment import (
    Investigation,
    Method,
    Projection,
    Record,
    Report,
    ScientificMethod,
    Scope,
)
from amarth.observations import ObservationWindow
from amarth.structural import AdditiveModel, ConditionalEffect

__all__ = ["Investigation", "Report", "investigate"]


def _comparison_refusal(
    left: Record,
    right: Record,
    cohorts: dict[str, pd.Index],
    native_methods: set[str],
) -> str | None:
    """Check that the v1 plan binds the same contrast and ordered rows."""
    if left.method != right.method:
        return "different_methods"
    if left.detail != right.detail:
        return "different_estimands"
    # An extension's free-text detail cannot bind a population or intervention.
    if left.method not in native_methods:
        return "unbound_estimand"
    rows = cohorts[left.graph]
    if (
        left.samples != len(rows)
        or right.samples != len(rows)
        or not rows.equals(cohorts[right.graph])
    ):
        return "different_cohorts"
    return None


def _describe_difference(scope: Scope, left: Record, right: Record) -> Record:
    """Report model sensitivity without a joint test of the paired difference."""
    if left.value is None or right.value is None:
        raise ValueError("Missing estimated total")
    disjoint = (
        left.upper is not None
        and right.lower is not None
        and left.upper < right.lower
    ) or (
        right.upper is not None
        and left.lower is not None
        and right.upper < left.lower
    )
    return scope.record(
        SEARCH,
        "comparison",
        "evaluated",
        "descriptive_difference_disjoint_intervals"
        if disjoint
        else "descriptive_difference",
        source=left.graph,
        target=right.graph,
        lag=0,
        value=left.value - right.value,
        samples=left.samples,
    )


def _compare(
    scope: Scope,
    findings: list[Record],
    cohorts: dict[str, pd.Index],
    native_methods: set[str],
) -> list[Record]:
    """Emit at most one comparison per graph pair and retain all totals."""
    totals: dict[str, list[Record]] = {}
    for record in findings:
        if record.kind == "total" and record.status == "estimated":
            totals.setdefault(record.graph, []).append(record)

    comparisons: list[Record] = []
    for source, target in combinations(totals, 2):
        reason = "ambiguous_totals"
        if len(totals[source]) == len(totals[target]) == 1:
            (left,) = totals[source]
            (right,) = totals[target]
            reason = _comparison_refusal(left, right, cohorts, native_methods)
            if reason is None:
                comparisons.append(_describe_difference(scope, left, right))
                continue
        comparisons.append(
            scope.record(
                SEARCH,
                "comparison",
                "abstained",
                reason,
                source=source,
                target=target,
                samples=0,
                lag=0,
            )
        )
    return comparisons


def _admit_record(scope: Scope, contract: Method, result: Record) -> Record:
    """Revalidate provider fields, including unchecked model_copy updates."""
    record = Record.model_validate(vars(result), strict=True)
    if (
        scope.graph is None
        or record.method != contract.name
        or record.graph != scope.graph.name
        or record.scale != scope.scale
        or record.samples > len(scope.frame)
        or record.kind == "comparison"
        or (
            record.kind != "identification"
            and record.kind not in contract.capabilities
        )
    ):
        raise ValueError("Method violated its declared scope")
    if (
        record.source not in scope.frame.columns
        or record.target not in scope.frame.columns
    ):
        raise ValueError("Method reported a variable outside its projection")
    if record.kind in ("identification", "total"):
        _check_contrast(scope, record)
    return record


def _check_contrast(scope: Scope, record: Record) -> None:
    """Bind the decision and estimate to the plan's one complete-case cohort."""
    # Investigation requires an outcome lag of zero.
    lag = next(
        v.lag for v in scope.plan.variables if v.name == scope.plan.treatment
    )
    if (
        record.source != scope.plan.treatment
        or record.target != scope.plan.outcome
        or record.lag != lag
        or record.samples != len(scope.frame)
    ):
        raise ValueError("Method substituted the study contrast or cohort")
    if record.status == "abstained":
        return
    if record.kind == "identification":
        numbers = (record.value, record.lower, record.upper, record.probability)
        if record.status != "identified" or any(n is not None for n in numbers):
            raise ValueError("Expected a symbolic identification decision")
    elif record.status != "estimated" or record.value is None:
        raise ValueError("Expected a numerical total estimate")


def _provider_records(
    scope: Scope, method: ScientificMethod, contract: Method
) -> tuple[Record, ...]:
    """Admit one complete method response without borrowing another decision."""
    # The admitted frame contains only scalar numeric cells. Pandas may share
    # index storage even on a deep frame copy, so isolate both axes as well.
    frame = scope.frame.copy(deep=True)
    frame.index = scope.frame.index.copy(deep=True)
    frame.columns = scope.frame.columns.copy(deep=True)
    private = Scope(scope.plan, scope.scale, frame, scope.graph)
    records = tuple(
        _admit_record(scope, contract, record)
        for record in method.evaluate(private)
    )

    decision: Record | None = None
    seen_total = False
    for record in records:
        if record.kind == "identification":
            if decision is not None or seen_total:
                raise ValueError("Duplicate or late identification decision")
            decision = record
        elif record.kind == "total":
            if seen_total:
                raise ValueError("Duplicate total for the same contrast")
            seen_total = True
            if record.status == "estimated" and (
                decision is None or decision.status != "identified"
            ):
                raise ValueError(
                    "Estimated total requires prior identification"
                )
    return records


def _evaluate(
    scope: Scope, methods: tuple[ScientificMethod, ...]
) -> tuple[list[Record], tuple[Cohort, ...]]:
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
            findings.extend(_provider_records(candidate, method, contract))
    native_methods = {
        method.contract.name
        for method in methods
        if type(method) in (AdditiveModel, ConditionalEffect)
    }
    findings.extend(_compare(scope, findings, cohorts, native_methods))
    return findings, tuple(
        Cohort(
            samples=len(rows),
            positions=sha256(rows.to_numpy(dtype="<i8").tobytes()).hexdigest(),
        )
        for rows in cohorts.values()
    )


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
    predecessor: str | None = None,
) -> Report:
    """Run bounded discovery and test only explicitly hypothesized mechanisms."""
    engines = configured_methods(plan) if methods is None else methods
    names = {engine.contract.name for engine in engines}
    if not engines or SEARCH.name in names or len(names) != len(engines):
        raise ValueError("Invalid scientific composition")
    basis = Basis(
        source=source_digest(window),
        start=window.start,
        end=window.end,
        predecessor=predecessor,
    )
    records: list[Record] = []
    selection: list[Cohort] = []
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
        findings, cohorts = _evaluate(scope, engines)
        records.extend(findings)
        selection.extend(cohorts)
    projection = Projection(
        plan=plan,
        methods=(SEARCH, *(m.contract for m in engines)),
        evidence=digest.hexdigest(),
        bucket_seconds=window.bucket.total_seconds(),
        records=tuple(records),
    )
    return Report(
        plan=projection.plan,
        methods=projection.methods,
        evidence=projection.evidence,
        bucket_seconds=projection.bucket_seconds,
        records=projection.records,
        dossier=assemble(projection, basis, tuple(selection)),
    )
