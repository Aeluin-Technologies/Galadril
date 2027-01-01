"""Audit allocation and ranking support after exact historical reproduction."""

import json
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from science.causrca_eval import expert_edges
from science.causrca_eval.checks import Graph, alarm_parents
from science.causrca_eval.opportunity import Totals, ceilings, conditional
from science.causrca_eval.opportunity_oracle import check_seats
from science.causrca_eval.runner import SYSTEMS
from science.causrca_eval.triage_plan import schedule
from science.causrca_eval.triage_replay import (
    Outcome,
    Panel,
    Summary,
    replay,
    report,
)
from science.causrca_eval.triage_score import Ranking, Shares, merit
from science.causrca_eval.triage_train import Case
from science.evidence import publish

_PLAN = "84f200495b8f6bf878b041bc65bb37f473469fd86558d1fe847d5e923641e7c4"
_SCORE = "dc4d54dcbe7e6f57dcb9b64896aee76b039147ec99ba686f7a453e98a197d689"


class Support(TypedDict):
    """Scores of the providers and two outcome-informed AP witnesses."""

    initial: Summary
    graph: Summary
    official: Summary
    selective_witness: Summary
    reorder_witness: Summary
    promotion_loss: str
    operator_loss: str
    support_loss: str
    missing: int


class Results(TypedDict):
    """Exact conditional scores for a single subsystem or the whole split."""

    n: int
    calls: str
    same_mix: str
    sealed: str
    stratum: str
    individual: str
    full: Support


def _limits(
    case: Case, actual: Ranking, graph: Graph
) -> tuple[Ranking, Ranking]:
    groups = alarm_parents(case.current.alarms or frozenset[str](), graph)
    parents = frozenset(item for group in groups for item in group)
    return ceilings(actual, case.current.ranking, parents, case.graph)


def _support(panel: Panel, graph: Graph) -> Support:
    pairs = tuple(zip(panel.cases, panel.labels, strict=True))
    limits = tuple(_limits(c, actual, graph) for c, actual in pairs)
    n = len(pairs)
    selective = tuple(
        Outcome(y, c.current.ranking, ranks[0], None)
        for (c, y), ranks in zip(pairs, limits, strict=True)
    )
    reordered = tuple(
        Outcome(y, c.current.ranking, ranks[1], None)
        for (c, y), ranks in zip(pairs, limits, strict=True)
    )
    rows = tuple(Outcome(y, c.current.ranking, c.graph, None) for c, y in pairs)
    expert = tuple(
        Outcome(y, c.current.ranking, c.official, None) for c, y in pairs
    )
    full = (Fraction(1),) * n

    def average(items: tuple[Outcome, ...]) -> Fraction:
        return sum((merit(r.actual, r.advised) for r in items), Fraction()) / n

    g, u, v = average(rows), average(selective), average(reordered)
    return Support(
        initial=report(rows, (Fraction(),) * n),
        graph=report(rows, full),
        official=report(expert, full),
        selective_witness=report(selective, full),
        reorder_witness=report(reordered, full),
        promotion_loss=str(u - g),
        operator_loss=str(v - u),
        support_loss=str(1 - v),
        missing=sum(not set(r.actual).issubset(r.initial) for r in rows),
    )


def _allocation(
    panel: Panel, shares: Shares
) -> tuple[dict[str, Totals], Shares]:
    systems = tuple(c.key.system for c in panel.cases)
    strata = tuple(c.current.stratum for c in panel.cases)
    gains = tuple(
        Outcome(y, c.current.ranking, c.graph, None).gain
        for c, y in zip(panel.cases, panel.labels, strict=True)
    )
    totals: dict[str, Totals] = {}
    for system in SYSTEMS:
        members = tuple(s == system for s in systems)
        ids = tuple(i for i, use in enumerate(members) if use)
        if len({panel.cases[i].key.scenario for i in ids}) != 1:
            raise ValueError("Expected one scenario per subsystem")
        totals[system] = conditional(
            shares,
            members,
            tuple(strata[i] for i in ids),
            tuple(gains[i] for i in ids),
        )
    check_seats(shares, systems, strata, gains, totals)
    pooled = (
        sum((v[0] for v in totals.values()), Fraction()),
        sum((v[1] for v in totals.values()), Fraction()),
        sum((v[2] for v in totals.values()), Fraction()),
    )
    totals["all"] = pooled
    return totals, gains


def audit(panel: Panel, graph: Graph) -> dict[str, Results]:
    """Preserve each integer seat count and publish only grouped expectations."""
    strata = tuple(c.current.stratum for c in panel.cases)
    selected = schedule(strata, panel.model, "G", 7)["select"]
    if len(strata) != 14 or not all(strata) or sum(selected) != 7:
        raise ValueError("Unexpected eligibility or spend")
    totals, gains = _allocation(panel, selected)
    result: dict[str, Results] = {}
    for group, (uniform, grouped, best) in totals.items():
        ids = tuple(
            i
            for i, c in enumerate(panel.cases)
            if group in ("all", c.key.system)
        )
        subset = Panel(
            tuple(panel.cases[i] for i in ids),
            tuple(panel.labels[i] for i in ids),
            panel.model,
        )
        initial = sum(
            (
                merit(panel.labels[i], panel.cases[i].current.ranking)
                for i in ids
            ),
            Fraction(),
        )
        chosen = sum((selected[i] * gains[i] for i in ids), Fraction())
        if chosen > grouped:
            raise ArithmeticError("Sealed allocation exceeds stratum optimum")
        result[group] = Results(
            n=len(ids),
            calls=str(sum((selected[i] for i in ids), Fraction())),
            same_mix=str((initial + uniform) / len(ids)),
            sealed=str((initial + chosen) / len(ids)),
            stratum=str((initial + grouped) / len(ids)),
            individual=str((initial + best) / len(ids)),
            full=_support(subset, graph),
        )
    return result


def main() -> None:
    """Stop before releasing any results if previous actions or scores changed."""
    scores, panels = replay({"flat": [], "journal": []}, expected_plan=_PLAN)
    if sha256(scores).hexdigest() != _SCORE:
        raise ValueError("Historical score mismatch")
    source = Path("benchmarks/science/pilot/replay/machine.zip").resolve(
        strict=True
    )
    graph = tuple((e.source, e.target) for e in expert_edges(source, "full"))
    result = {key: audit(panel, graph) for key, panel in panels.items()}
    release = dict(plans_sha256=_PLAN, scores_sha256=_SCORE, splits=result)
    publish("opportunity.json", json.dumps(release, sort_keys=True).encode())


if __name__ == "__main__":
    main()
