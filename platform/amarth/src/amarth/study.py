"""Bounded causal search and evaluation over an admitted observation window."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations

import pandas as pd

from amarth.causal.alignment import aligned, grid
from amarth.causal.search import SEARCH, association, discover, object_search
from amarth.dossier import (
    Basis,
    Cohort,
    assemble,
    assess_method,
    question_key,
    source_digest,
)
from amarth.experiment import (
    Hypothesis,
    Investigation,
    Method,
    Projection,
    Record,
    Report,
    ScientificMethod,
    Scope,
)
from amarth.inquiry import (
    ContrastRequest,
    RevisionPlan,
    propose,
    propose_contrasts,
)
from amarth.observations import ObservationWindow
from amarth.structural import AdditiveModel, ConditionalEffect

__all__ = [
    "FollowUpReview",
    "Investigation",
    "Report",
    "investigate",
    "plan_revision",
    "replay_revision",
    "review_follow_up",
    "verify_selection",
]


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
    return record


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

    if scope.graph is None:
        raise ValueError("Missing provider graph")
    assess_method(
        scope.plan,
        scope.graph,
        len(scope.frame),
        contract,
        list(enumerate(records)),
    )
    return records


def _project(
    plan: Investigation,
    window: ObservationWindow,
    scale: int,
    update: Callable[[bytes], None],
) -> tuple[pd.DataFrame, Scope]:
    """Commit each unshifted grid in variable order before aligning lags."""
    data = grid(plan, window, scale)
    update(data.index.to_numpy(dtype="<i8").tobytes())
    update(data.to_numpy(dtype="<f8").tobytes())
    return data, Scope(plan, scale, aligned(plan, data))


def _graph_frame(scope: Scope, graph: Hypothesis) -> pd.DataFrame:
    """Apply complete-case selection to just the graph's measured columns."""
    names = sorted(
        graph.nodes.difference(graph.latent)
        | {scope.plan.treatment, scope.plan.outcome}
    )
    return scope.frame.loc[:, names].dropna()


def _cohort(rows: pd.Index) -> Cohort:
    """Preserve ordered elapsed ticks or original record and unit positions."""
    return Cohort(
        samples=len(rows),
        positions=sha256(rows.to_numpy(dtype="<i8").tobytes()).hexdigest(),
    )


def verify_selection(report: Report, window: ObservationWindow) -> None:
    """Reconcile a validated report with the caller's admitted scalar inputs.

    Replay only the deterministic projection, including retired hypotheses.
    This checks the recorded selection. It cannot establish which inputs a
    provider actually consumed, authorize the window or validate its lineage.

    Raises:
        ValueError: The roster, schedule, grid evidence or ordered graph
            cohorts disagree with the admitted window.
    """
    dossier = report.dossier
    if (
        dossier.start != window.start
        or dossier.end != window.end
        or report.bucket_seconds != window.bucket.total_seconds()
        or dossier.source != source_digest(window)
    ):
        raise ValueError("Study source or schedule mismatch")

    digest = sha256()
    proposals = iter(dossier.proposals)
    for scale in report.plan.scales:
        _, scope = _project(report.plan, window, scale, digest.update)
        for graph in report.plan.graphs:
            proposal = next(proposals, None)
            if (
                proposal is None
                or proposal.scale != scale
                or proposal.graph != graph.name
                or proposal.cohort != _cohort(_graph_frame(scope, graph).index)
            ):
                raise ValueError("Study graph cohort mismatch")
    if (
        next(proposals, None) is not None
        or digest.hexdigest() != report.evidence
    ):
        raise ValueError("Study selection evidence mismatch")


def _evaluate(
    scope: Scope, methods: tuple[ScientificMethod, ...]
) -> tuple[list[Record], tuple[Cohort, ...]]:
    plan = scope.plan
    findings: list[Record] = []
    cohorts: dict[str, pd.Index] = {}
    for graph in plan.graphs:
        frame = _graph_frame(scope, graph)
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
            refusal: str | None = None
            if len(frame) < contract.minimum_samples:
                refusal = "insufficient_samples"
            elif not set(contract.assumptions).issubset(graph.assumptions):
                refusal = "missing_assumptions"
            elif contract.identification == "dowhy.backdoor":
                admission = graph.adjustment_graph(plan.treatment, plan.outcome)
                if isinstance(admission, str):
                    refusal = admission
            if refusal is not None:
                findings.append(
                    candidate.record(
                        contract,
                        "identification",
                        "abstained",
                        refusal,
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
    return findings, tuple(_cohort(rows) for rows in cohorts.values())


def configured_methods(plan: Investigation) -> tuple[ScientificMethod, ...]:
    """Bind the native scientific implementations without loading names from untrusted input."""
    return (
        (AdditiveModel(),) if plan.modifier is None else (ConditionalEffect(),)
    )


def method_identity(plan: Investigation) -> tuple[Method, ...]:
    """Bind the selected adapters, including search, before cache admission."""
    return (SEARCH, *(engine.contract for engine in configured_methods(plan)))


def plan_revision(
    plan: Investigation, bucket_seconds: float, raw: str
) -> RevisionPlan:
    """Prepare the explicit successor of a caller-authenticated study document."""
    encoded = raw.encode()
    if plan.previous_run is None or len(encoded) > 1_048_576:
        raise ValueError("Expected bounded study predecessor")
    parent = Report.model_validate_json(encoded, strict=True)
    if parent.dossier.question != question_key(
        plan, bucket_seconds
    ) or parent.methods != method_identity(parent.plan):
        raise ValueError("Incompatible predecessor")
    _, selected = method_identity(plan)
    excluded = (
        ConditionalEffect.contract
        if plan.modifier is None
        else AdditiveModel.contract
    )
    return propose(
        plan, parent, sha256(encoded).hexdigest(), selected.name, excluded.name
    )


def replay_revision(parent_run: str, parent_raw: str, child_raw: str) -> Report:
    """Recompute one transition after the host has authorized both exact documents.

    The parent run key must come from the authenticated read. No earlier
    transition is verified transitively and no fitted effect is re-estimated.
    """
    encoded = child_raw.encode()
    if len(encoded) > 1_048_576:
        raise ValueError("Expected bounded study successor")
    child = Report.model_validate_json(encoded, strict=True)
    if (
        child.plan.previous_run != parent_run
        or child.methods != method_identity(child.plan)
    ):
        raise ValueError("Incompatible study successor")
    expected = plan_revision(child.plan, child.bucket_seconds, parent_raw)
    if (
        child.dossier.revision_plan != expected
        or child.dossier.predecessor != expected.predecessor
    ):
        raise ValueError("Invalid revision plan")
    return child


@dataclass(frozen=True, slots=True, repr=False)
class FollowUpReview:
    """Keep proposals and refusals alongside unranked, private requests."""

    report: Report
    requests: tuple[ContrastRequest, ...]


def review_follow_up(
    parent_run: str, parent_raw: str, child_raw: str
) -> FollowUpReview:
    """Request further evidence after replay of two authorized documents.

    The caller must authenticate both reads and recheck authority before
    any use. This private projection grants no permission to acquire data.
    Empty requests leave all existing observational probes in the report.
    """
    report = replay_revision(parent_run, parent_raw, child_raw)
    guide = report.dossier.revision_plan
    if guide is None:
        raise ValueError("Missing replayed revision plan")
    return FollowUpReview(report, propose_contrasts(report.plan, guide))


def investigate(
    plan: Investigation,
    window: ObservationWindow,
    *,
    methods: tuple[ScientificMethod, ...] | None = None,
    predecessor: str | None = None,
    revision_plan: RevisionPlan | None = None,
) -> Report:
    """Run bounded discovery and test only explicitly hypothesized mechanisms."""
    if revision_plan is not None and revision_plan.version != 2:
        raise ValueError("Historical revision plan cannot issue a new study")
    if (plan.previous_run is None) != (
        revision_plan is None
    ) or predecessor != (revision_plan.predecessor if revision_plan else None):
        raise ValueError("Missing or incompatible revision plan")
    engines = configured_methods(plan) if methods is None else methods
    names = {engine.contract.name for engine in engines}
    if not engines or SEARCH.name in names or len(names) != len(engines):
        raise ValueError("Invalid scientific composition")
    basis = Basis(
        source=source_digest(window),
        start=window.start,
        end=window.end,
        predecessor=predecessor,
        revision_plan=revision_plan,
    )
    records: list[Record] = []
    selection: list[Cohort] = []
    digest = sha256()
    for scale in plan.scales:
        data, scope = _project(plan, window, scale, digest.update)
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
