"""Translate a bounded authorized snapshot into a conditional Amarth study."""

from dataclasses import dataclass

from amarth.discovery.constraint import Matrix
from amarth.experiment import Investigation
from amarth.knowledge.classes import (
    Arrow,
    Members,
    Prices,
    checks,
    common_set,
    complete,
    directions,
    plan_for,
    unanimous,
)
from amarth.knowledge.records import Scope, Snapshot, parse, restrictions


@dataclass(frozen=True, slots=True)
class Decision:
    """Keep the original alternatives and distinguish assumptions from implications."""

    unrestricted: Members
    plan: Investigation
    evidence: Snapshot
    reviewed: Snapshot
    competitors: tuple[str, ...]
    contested: bool
    premises: tuple[Arrow, ...]
    forced: tuple[Arrow, ...]
    adjustment: tuple[str, ...] | None
    next_checks: tuple[Arrow, ...]


@dataclass(frozen=True, slots=True)
class Question:
    """Bind all non-historical inputs of a single conditional projection."""

    names: tuple[str, ...]
    matrix: Matrix
    scope: Scope
    prices: Prices
    budget: int

    def select(
        self, rows: Snapshot, pins: Snapshot
    ) -> tuple[Snapshot, Snapshot]:
        """Retain all relevant rows, including unreviewed objections and absences."""
        if self.scope.target == self.scope.origin:
            raise ValueError("Expected distinct source and target")
        relevant = tuple(r for r in rows if self.scope.includes(r))
        return relevant, tuple(r for r in relevant if r in pins)

    def evaluate(self, data: Snapshot, reviews: Snapshot) -> Decision:
        """Refine the entire CPDAG conditionally. Never truncate contradictory sets."""
        rows, pins = self.select(data, reviews)
        original = complete(self.names, self.matrix)
        premises, contested = restrictions(self.scope, rows, pins)
        eligible = tuple(g for g in original if set(premises) <= directions(g))
        contested |= not eligible or challenged(
            rows, self.scope.target, unanimous(eligible)
        )
        if contested:
            eligible = original
        plan = plan_for(self.names, self.scope.target, eligible)
        common = unanimous(eligible)
        return Decision(
            original,
            plan,
            rows,
            pins,
            tuple(r.key for r in rows if r.predicate == "candidate"),
            contested,
            premises,
            tuple(sorted(common)),
            None if contested else common_set(plan),
            checks(eligible, self.prices, self.budget),
        )


def challenged(rows: Snapshot, target: str, forced: frozenset[Arrow]) -> bool:
    """Check local objections even to an implied or hypothetical direction."""
    for row in rows:
        if row.context != target or row.predicate != "edge":
            continue
        opposed = row.pair if row.sign == "neg" else (row.object, row.subject)
        if opposed in forced:
            return True
    return False


def project(
    names: tuple[str, ...],
    matrix: Matrix,
    target: str,
    origin: str,
    profile: str,
    data: bytes,
    reviews: bytes,
    prices: Prices,
    budget: int,
) -> Decision:
    """Construct an assumed study from a current, independently reviewed release.

    The host must authorize the entire closed snapshot before each call. The
    review manifest pins exact rows. It cannot supply any missing assertion.
    Names x and y denote treatment and outcome. No feedback or effect transfer
    is authorized by the resulting plan.
    """
    scope = Scope(target=target, origin=origin, profile=profile)
    return Question(names, matrix, scope, prices, budget).evaluate(
        parse(data), parse(reviews)
    )


class Review:
    """Hold only a single reauthorized projection during a private review."""

    def __init__(self) -> None:
        self._previous: tuple[Question, Decision] | None = None

    def clear(self) -> None:
        """Drop all prior evidence on denial or at the end of the session."""
        self._previous = None

    def refresh(
        self, question: Question, rows: Snapshot, pins: Snapshot
    ) -> tuple[Decision, bool]:
        """Reuse only after comparing a new complete and authorized selection.

        Clear before computing to avoid fallback on exceptions. The caller must
        also clear on denial before this method, including reader failures.
        """
        previous = self._previous
        self.clear()
        evidence, reviewed = question.select(rows, pins)
        if previous is not None:
            old, result = previous
            if (
                old == question
                and result.evidence == evidence
                and result.reviewed == reviewed
            ):
                self._previous = previous
                return result, True
        result = question.evaluate(evidence, reviewed)
        self._previous = question, result
        return result, False
