"""Plan independent direction checks for one conditional total-effect question.

Only the test-only knowledge profile may supply graphs. A successful search
bounds review cost given perfect answers. It does not predict those answers
or certify assumptions, identification in the actual system or authorization.
"""

from dataclasses import dataclass
from typing import Literal

from amarth.knowledge.classes import (
    Arrow,
    Members,
    common_set,
    directions,
    plan_for,
    unanimous,
)
from amarth.knowledge.records import Snapshot
from amarth.knowledge.reuse import Decision, Question, challenged


@dataclass(frozen=True, slots=True, repr=False)
class Route:
    """One conditional decision and the cheapest worst-case cost to settle it.

    A pair in first names the priced adjacency in offer order. Neither
    direction is endorsed. All optimal first checks are retained if affordable.
    None for cost means no guaranteed strategy or a contested snapshot.
    A refusal is terminal and never supplies an effect or an adjustment.
    """

    state: Literal["adjustable", "refusal", "open", "contested"]
    adjustment: tuple[str, ...] | None = None
    cost: int | None = None
    first: tuple[Arrow, ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class Advice:
    """Preserve the original review alongside two separate sensitivity analyses.

    The initial graph-reduction choices are historical comparators only.
    Both retain the same offers and local objections even without relying on
    reviewed directions. Neither alternative can authorize an action.
    An identical answer without premises is not independent confirmation.
    """

    initial: Decision
    conditional: Route
    without_premises: Route


def _validate(question: Question) -> None:
    if type(question.budget) is not int or question.budget < 0:
        raise ValueError("Expected a nonnegative integer budget")
    if type(question.prices) is not tuple or len(question.prices) > 6:
        raise ValueError("Invalid review menu")
    for offer in question.prices:
        if type(offer) is not tuple or len(offer) != 3:
            raise ValueError("Invalid review offer")
        a, b, price = offer
        if (
            type(a) is not str
            or type(b) is not str
            or type(price) is not int
            or price <= 0
        ):
            raise ValueError(
                "Expected named endpoints and a positive integer price"
            )


def _terminal(question: Question, members: Members) -> Route | None:
    plan = plan_for(question.names, question.scope.target, members)
    adjustment = common_set(plan)
    if adjustment is not None:
        return Route("adjustable", adjustment, 0)
    if all(
        graph.adjustment_graph(plan.treatment, plan.outcome)
        == "no_directed_path"
        for graph in members
    ):
        return Route("refusal", cost=0)
    return None


def _search(question: Question, members: Members, evidence: Snapshot) -> Route:
    """Minimize the total cost of the worst branch, with at most three splits."""
    if challenged(evidence, question.scope.target, unanimous(members)):
        return Route("contested")
    terminal = _terminal(question, members)
    if terminal is not None:
        return terminal
    costs: dict[Arrow, int] = {}
    for a, b, price in question.prices:
        forward = tuple(g for g in members if (a, b) in directions(g))
        reverse = tuple(g for g in members if (b, a) in directions(g))
        if not forward or not reverse:
            continue
        left = _search(question, forward, evidence).cost
        right = _search(question, reverse, evidence).cost
        if left is not None and right is not None:
            costs[a, b] = price + max(left, right)
    if not costs:
        return Route("open")
    best = min(costs.values())
    first = tuple(
        sorted(
            e for e, c in costs.items() if c == best and c <= question.budget
        )
    )
    return Route("open", cost=best, first=first)


def advise(question: Question, rows: Snapshot, pins: Snapshot) -> Advice:
    """Compare effect-directed and graph-directed reviews in a fresh scope.

    Args:
        question: Original admitted CPDAG, object, endpoints and priced offers.
        rows: Complete, current and authorized knowledge snapshot for this call.
        pins: Exact independently reviewed records from the same authorized cut.

    Returns:
        An offline proposal assuming every offered review can independently
        establish precedence on an adjacent pair. Rebuild the question with
        remaining budget and fresh authorization after any actual observation.
        An absent, conflicting or denied answer cannot resolve a branch.

    Raises:
        ValueError: Invalid class, scope, duplicate offer or nonexistent edge.
    """
    _validate(question)
    decision = question.evaluate(rows, pins)
    skeleton = {
        frozenset(edge) for edge in directions(decision.unrestricted[0])
    }
    if any(frozenset((a, b)) not in skeleton for a, b, _ in question.prices):
        raise ValueError("Reviews must refer to existing adjacencies")
    if decision.contested:
        blocked = Route("contested")
        return Advice(decision, blocked, blocked)
    baseline = _search(question, decision.unrestricted, decision.evidence)
    active = decision.plan.graphs
    conditional = (
        baseline
        if active == decision.unrestricted
        else _search(question, active, decision.evidence)
    )
    return Advice(decision, conditional, baseline)
