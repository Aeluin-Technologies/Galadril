"""Derive private, graph-specific scientific proposals from a scalar run."""

from __future__ import annotations

import json
from datetime import UTC
from hashlib import sha256
from operator import not_
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from amarth.estimation.adjustment import replay_adjustment
from amarth.inquiry import FollowUp, RevisionPlan

if TYPE_CHECKING:
    from amarth.experiment import (
        Hypothesis,
        Investigation,
        Method,
        Projection,
        Record,
    )
    from amarth.observations import ObservationWindow

type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Offset = Annotated[int, Field(ge=0, lt=512)]


class _Frozen(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


class Cohort(_Frozen):
    """Commit to the ordered positions in the declared input and panel axes."""

    samples: int = Field(ge=0, le=8192)
    positions: Digest


class Verdict(_Frozen):
    """One provider's conditional answers, without pooling or formal promotion."""

    method: str
    records: tuple[Offset, ...]
    identification: Literal["identified", "abstained", "unassessed"]
    estimation: Literal["estimated", "abstained", "unassessed"]
    robustness: Literal["diagnostic_only", "unassessed"]
    refutation: Literal["unassessed"] = "unassessed"
    invariance: Literal["unassessed"] = "unassessed"
    temporal: Literal["unassessed"] = "unassessed"
    formal: Literal["unassessed"] = "unassessed"


class Proposal(_Frozen):
    """Reference one graph, its assumptions, records and unresolved alternatives."""

    graph: str
    scale: int
    structure: Literal["assumed", "invalidated"]
    declarations: tuple[Offset, ...]
    rivals: tuple[str, ...]
    cohort: Cohort
    verdicts: tuple[Verdict, ...]
    next_step: FollowUp


class Basis(_Frozen):
    """Private provenance of the scalar projection within the caller's authority."""

    source: Digest
    start: AwareDatetime
    end: AwareDatetime
    predecessor: Digest | None
    revision_plan: RevisionPlan | None = Field(default=None, exclude_if=not_)


class Dossier(Basis):
    """Versioned companion to the stable analytical record projection."""

    version: Literal[1] = 1
    question: Digest
    population: Literal["complete_cases_by_graph"] = "complete_cases_by_graph"
    identity: Literal["unassessed"] = "unassessed"
    context: tuple[Offset, ...]
    proposals: tuple[Proposal, ...]
    next_step: Literal["review_proposals", "specify_structure"]
    commitment: Digest


def source_digest(window: ObservationWindow) -> str:
    """Bind the ordered admitted roster including rows considered for object search."""
    digest = sha256(b"amarth.scalar.roster.v1\0")
    for row in window.observations:
        payload = json.dumps(
            (
                row.observation_id,
                row.graph_node_id,
                row.observed_at.isoformat(),
                row.observation_type,
                row.scalar_values,
            ),
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def question_key(plan: Investigation, bucket_seconds: float) -> str:
    """Keep the sampling frame and contrast invariant across scientific revisions."""
    fields = {
        "version",
        "variables",
        "treatment",
        "outcome",
        "control",
        "intervention",
        "modifier",
        "independent_units",
        "max_samples",
        "scales",
    }
    digest = sha256(b"amarth.scalar.question.v1\0")
    digest.update(plan.model_dump_json(include=fields).encode())
    digest.update(bucket_seconds.hex().encode())
    return digest.hexdigest()


def _check_contrast(plan: Investigation, samples: int, record: Record) -> None:
    """Bind the decision and estimate to the plan's one complete-case cohort."""
    # Investigation requires an outcome lag of zero.
    lag = next(v.lag for v in plan.variables if v.name == plan.treatment)
    if (
        record.source != plan.treatment
        or record.target != plan.outcome
        or record.lag != lag
        or record.samples != samples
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


def _check_identification(
    plan: Investigation, graph: Hypothesis, method: Method, record: Record
) -> None:
    """Recheck the declared profile without inferring support from a digest."""
    if record.samples < method.minimum_samples or not set(
        method.assumptions
    ).issubset(graph.assumptions):
        raise ValueError("Missing method prerequisites")
    if method.identification != "dowhy.backdoor":
        return
    dag = graph.adjustment_graph(plan.treatment, plan.outcome)
    if isinstance(dag, str):
        raise ValueError("Outside the observed backdoor profile")
    conditional = method.estimation == "econml.LinearDML"
    if conditional and (plan.modifier is None or plan.block_size != 1):
        raise ValueError("Missing independent cross-fit design")
    replay_adjustment(
        dag,
        plan.treatment,
        plan.outcome,
        record.detail,
        plan.modifier if conditional else None,
    )


_CONTEXT = frozenset(
    {
        ("scope", "evaluated"),
        ("scope", "associated"),
        ("association", "associated"),
        ("discovery", "associated"),
        ("discovery", "abstained"),
        ("comparison", "evaluated"),
        ("comparison", "abstained"),
    }
)


def _check_context(run: Projection, row: Record) -> None:
    """A search row cannot bypass the structural provider's admission."""
    if row.method != run.methods[0].name or row.scale not in run.plan.scales:
        raise ValueError("Unbound search evidence")
    if (row.kind, row.status) in _CONTEXT:
        return
    if not run.plan.graphs and (row.kind, row.status, row.detail) == (
        "identification",
        "abstained",
        "no_structural_assumptions",
    ):
        return
    raise ValueError("Search cannot assert structural effects")


_DOWNSTREAM = {
    "direct": "estimated",
    "indirect": "estimated",
    "heterogeneity": "estimated",
    "mechanism": "estimated",
    "attribution": "estimated",
    "intervention": "simulated",
    "counterfactual": "simulated",
    "sensitivity": "evaluated",
    "robustness": "evaluated",
    "placebo": "evaluated",
}


def assess_method(
    plan: Investigation,
    graph: Hypothesis,
    samples: int,
    method: Method,
    rows: list[tuple[int, Record]],
) -> Verdict:
    """Apply the same contrast and sequencing checks at issue time and on replay."""
    identified: Literal["identified", "abstained", "unassessed"] = "unassessed"
    total: Literal["estimated", "abstained", "unassessed"] = "unassessed"
    diagnostic = False
    for _, record in rows:
        if (
            record.kind != "identification"
            and record.kind not in method.capabilities
        ):
            raise ValueError("Outside declared method capabilities")
        if record.kind in ("identification", "total"):
            _check_contrast(plan, samples, record)
        if record.kind == "identification":
            if (
                identified != "unassessed"
                or total != "unassessed"
                or record.status not in ("abstained", "identified")
            ):
                raise ValueError("Invalid identification sequence")
            identified = record.status
            if identified == "identified":
                _check_identification(plan, graph, method, record)
        elif record.kind == "total":
            if total != "unassessed" or record.status not in (
                "estimated",
                "abstained",
            ):
                raise ValueError("Invalid total sequence")
            if record.status == "estimated" and identified != "identified":
                raise ValueError("Total without same-provider identification")
            total = record.status
        elif (
            method.identification == "dowhy.backdoor"
            and record.status != "abstained"
        ):
            if (
                identified != "identified"
                or total != "estimated"
                or record.status != _DOWNSTREAM.get(record.kind)
                or record.value is None
                or record.samples != samples
            ):
                raise ValueError("Invalid downstream claim")
        if (
            record.kind in ("sensitivity", "robustness")
            and record.status == "evaluated"
        ):
            diagnostic = True
    return Verdict(
        method=method.name,
        records=tuple(i for i, _ in rows),
        identification=identified,
        estimation=total,
        robustness="diagnostic_only" if diagnostic else "unassessed",
    )


def _follow_up(graph: Hypothesis, rows: list[tuple[int, Record]]) -> FollowUp:
    """Identify a missing check without claiming that a measurement will suffice."""
    if graph.status == "invalidated":
        return "review_invalidation"
    reasons = {r.detail for _, r in rows if r.status == "abstained"}
    if "insufficient_samples" in reasons:
        return "collect_complete_cases"
    if "latent_backdoor_not_excluded" in reasons:
        return "investigate_shared_causes"
    if "missing_assumptions" in reasons:
        return "justify_assumptions"
    if reasons & {
        "outside_observed_support",
        "no_treatment_overlap",
        "outside_modifier_support",
        "outside_adjustment_support",
    }:
        return "check_treatment_support"
    if not reasons and any(
        r.kind == "total" and r.status == "estimated" for _, r in rows
    ):
        return "independent_intervention_contrast"
    return "review_method_requirements"


def _proposal(
    run: Projection,
    scale: int,
    graph: Hypothesis,
    cohort: Cohort,
    rows: list[tuple[int, Record]],
) -> Proposal:
    search, *providers = run.methods
    declarations = [(i, r) for i, r in rows if r.method == search.name]
    if (
        len(declarations) != len(graph.edges)
        or cohort.samples > run.plan.max_samples
    ):
        raise ValueError("Incomplete graph or cohort")
    for (_, row), edge in zip(declarations, graph.edges, strict=True):
        if any(
            number is not None
            for number in (row.value, row.lower, row.upper, row.probability)
        ):
            raise ValueError("Graph declarations must be symbolic")
        if (
            row.kind,
            row.status,
            row.source,
            row.target,
            row.samples,
            row.detail,
        ) != (
            "hypothesis",
            graph.status,
            edge.source,
            edge.target,
            cohort.samples,
            ",".join(graph.assumptions),
        ):
            raise ValueError("Inconsistent hypothesis evidence")
    if graph.status == "invalidated" and len(rows) != len(declarations):
        raise ValueError("Retired hypothesis has active evidence")
    verdicts = tuple(
        assess_method(
            run.plan,
            graph,
            cohort.samples,
            method,
            [(i, r) for i, r in rows if r.method == method.name],
        )
        for method in providers
        if graph.status != "invalidated"
    )
    return Proposal(
        graph=graph.name,
        structure=graph.status,
        scale=scale,
        declarations=tuple(i for i, _ in declarations),
        rivals=tuple(other.name for other in run.plan.graphs if other != graph),
        cohort=cohort,
        verdicts=verdicts,
        next_step=_follow_up(graph, rows),
    )


def assemble(
    run: Projection, basis: Basis, cohorts: tuple[Cohort, ...]
) -> Dossier:
    """Partition every record exactly once and commit the complete run for replay."""
    if basis.start.astimezone(UTC) >= basis.end.astimezone(UTC) or (
        run.plan.previous_run is None
    ) != (basis.predecessor is None):
        raise ValueError("Incomplete investigation lineage")
    if len(run.methods) < 2 or len(
        {method.name for method in run.methods}
    ) != len(run.methods):
        raise ValueError("Ambiguous providers")
    if basis.revision_plan is not None and (
        basis.revision_plan.predecessor != basis.predecessor
        or len(run.methods) != 2
        or basis.revision_plan.selected != run.methods[1].name
    ):
        raise ValueError("Foreign revision plan")
    # Keep offsets in source order. Each scope consumes its own rows once.
    by_scope: dict[tuple[int, str], list[tuple[int, Record]]] = {}
    context: list[int] = []
    for i, row in enumerate(run.records):
        if row.graph:
            by_scope.setdefault((row.scale, row.graph), []).append((i, row))
        else:
            _check_context(run, row)
            context.append(i)
    scopes = ((s, g) for s in run.plan.scales for g in run.plan.graphs)
    proposals = tuple(
        _proposal(
            run, scale, graph, cohort, by_scope.get((scale, graph.name), [])
        )
        for (scale, graph), cohort in zip(scopes, cohorts, strict=True)
    )
    covered = list(context)
    for proposal in proposals:
        covered.extend(proposal.declarations)
        for decision in proposal.verdicts:
            covered.extend(decision.records)
    if sorted(covered) != list(range(len(run.records))):
        raise ValueError("Missing or repeated proposal evidence")
    digest = sha256(b"amarth.scalar.dossier.v1\0")
    digest.update(run.model_dump_json(exclude={"dossier"}).encode())
    digest.update(
        basis.model_dump_json(include=set(Basis.model_fields)).encode()
    )
    for cohort in cohorts:
        digest.update(cohort.model_dump_json().encode())
    return Dossier(
        start=basis.start,
        end=basis.end,
        source=basis.source,
        predecessor=basis.predecessor,
        revision_plan=basis.revision_plan,
        question=question_key(run.plan, run.bucket_seconds),
        context=tuple(context),
        proposals=proposals,
        next_step="review_proposals" if proposals else "specify_structure",
        commitment=digest.hexdigest(),
    )
