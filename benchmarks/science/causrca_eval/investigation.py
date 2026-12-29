"""Blinded diagnostic leads from existing rankings, never effect estimates."""

import json
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict

from science.causrca_eval.checks import (
    CheckPlan,
    Graph,
    Rivals,
    active_alarms,
    alarm_parents,
    minimal_covers,
    minimax_checks,
    parent_supersets,
)
from science.causrca_eval.ranking import score
from science.causrca_eval.runner import (
    bound_response,
    decode_ranking,
    projected_changes,
)

# Published test partitions in the frozen coordinator, before any labels.
BATCHES = ((2, 6), (5, 3), (8, 5))


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")


class Lead(_Frozen):
    """First observed transition, without imputing a missing initial state."""

    channel: str
    hypothesis: Literal["initiating_disturbance"] = "initiating_disturbance"
    status: Literal["unobserved", "no_change", "changed"]
    first_change: Decimal | None


class Diagnosis(_Frozen):
    """Keep the original provider order, including unobserved expert leads."""

    response_sha256: str
    ranking: tuple[str, ...]
    leads: tuple[Lead, ...]
    contrast: str
    request: str
    question: Literal["repair_effect_on_recurrence"] = (
        "repair_effect_on_recurrence"
    )
    effect: None = None
    obstruction: str = (
        "Timed case selection supplies no identified intervention assignment, "
        "matched counter-regime or validated mechanism for a repair effect."
    )


class Pair(_Frozen):
    """Two distinct information regimes observing the same anonymous prefix."""

    batch: int
    ordinal: int
    prefix_sha256: str
    autonomous: Diagnosis
    expert: Diagnosis


def _transitions(prefix: bytes) -> dict[str, Decimal | None]:
    initial: dict[str, str | Decimal] = {}
    changed: dict[str, Decimal | None] = {}
    for at, key, cell in projected_changes(prefix):
        initial.setdefault(key, cell)
        changed.setdefault(key, None)
        if changed[key] is None and cell != initial[key]:
            changed[key] = at
    if not initial:
        raise ValueError("empty diagnostic prefix")
    return changed


def _contrast(leads: tuple[Lead, ...]) -> tuple[str, str]:
    if not leads:
        return (
            "abstained",
            "Check telemetry coverage and controller state before naming a candidate.",
        )
    first = leads[0]
    if len(leads) == 1:
        return "single_lead", (
            f"Check {first.channel} against an independent instrument. "
            "A disagreement favors a logging or measurement fault."
        )
    second = leads[1]
    a, b = first.first_change, second.first_change
    if a is None or b is None:
        contrast = "insufficient_transitions"
    elif a == b:
        contrast = "tied_publications"
    else:
        contrast = (
            "first_published_earlier" if a < b else "second_published_earlier"
        )
    return contrast, (
        "Obtain synchronized controller commands and independent measurements "
        f"for {first.channel} and {second.channel} against a matched normal cycle. "
        "A departure before the rival while commands remain nominal supports "
        "that channel as initiator. A shared earlier command favors a common "
        "driver. A log-only departure favors a telemetry fault."
    )


def diagnose(prefix: bytes, response: bytes) -> Diagnosis:
    """Contrast the leading initiating-channel hypotheses without reranking."""
    ranking = decode_ranking(response)
    changes = _transitions(prefix)
    leads = tuple(
        Lead(
            channel=key,
            status="unobserved"
            if key not in changes
            else "no_change"
            if changes[key] is None
            else "changed",
            first_change=changes.get(key),
        )
        for key in ranking[:3]
    )
    contrast, request = _contrast(leads)
    return Diagnosis(
        response_sha256=sha256(response).hexdigest(),
        ranking=ranking,
        leads=leads,
        contrast=contrast,
        request=request,
    )


def freeze_pair(
    batch: int, ordinal: int, prefix: bytes, left: bytes, right: bytes
) -> Pair:
    """Verify both independent worker bindings against this same case."""
    digest = sha256(prefix).hexdigest()
    baseline = bound_response(left, ordinal, False, digest)
    expert = bound_response(right, ordinal, True, digest)
    return Pair(
        batch=batch,
        ordinal=ordinal,
        prefix_sha256=digest,
        autonomous=diagnose(prefix, baseline),
        expert=diagnose(prefix, expert),
    )


@dataclass(frozen=True)
class Grade:
    """Distinct recovery definitions on one fault run."""

    any_hit: bool
    all_hit: bool
    official_hit: bool
    ap: float | None


def evaluate(
    actual: tuple[str, ...], ranking: tuple[str, ...], k: int
) -> Grade:
    """Leave official AP undefined on abstention while counting missed runs."""
    official = score(actual, ranking, k)
    causes = set(actual)
    return Grade(
        bool(causes.intersection(ranking[:k])),
        causes.issubset(ranking[:k]),
        official.hit,
        official.ap,
    )


def plan_check(
    prefix: bytes, edges: Graph, *, include_redundant: bool = False
) -> CheckPlan:
    """Plan a graph-conditional inspection before observing the fault labels."""
    digest = sha256(prefix).hexdigest()
    graph = sha256(json.dumps(sorted(edges)).encode()).hexdigest()
    active = active_alarms(prefix)
    parents = alarm_parents(active or frozenset(), edges)
    rivals: Rivals = ()
    if active is None:
        status = "ambiguous_state"
    elif not active:
        status = "no_active_alarm"
    elif not all(parents):
        status = "uncovered_alarm"
    else:
        rivals = minimal_covers(parents)
        if not rivals:
            status = "beyond_budget"
        elif len(rivals) == 1:
            status = "single_cover"
        else:
            status = "check_available"
    checks = minimax_checks(rivals)
    if include_redundant:
        rivals = parent_supersets(parents, rivals)
        if len(rivals) > 1 and not checks:
            status = "unresolved"
    return CheckPlan(
        prefix_sha256=digest,
        graph_sha256=graph,
        repeated_edges=len(edges) - len(set(edges)),
        self_loops=sum(a == b for a, b in edges),
        status=status,
        rivals=rivals,
        checks=checks,
    )
