"""Private assignment verification for the fixed, paired sharp-null audit."""

from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from amarth.reassessment.authority import (
    Action,
    Authority,
    Evidence,
    Scope,
    authorize,
    require_exact_type,
    validate_evidence,
)
from verification.randomization import Verdict as Verdict
from verification.randomization import critical


class Order(Enum):
    """Fixed source order or maximum reduction in the remaining sum range."""

    SOURCE = "source"
    LARGEST = "largest"


@dataclass(frozen=True, slots=True)
class Orientation:
    """One direct correspondence observed by the custodian, never a guess."""

    index: int
    sign: int
    evidence: Evidence


class Custodian(Authority, Protocol):
    """Trusted holder of the fixed pair roster and true correspondence records.

    Authenticate the scope, bind its snapshot to the design and measurements,
    and reject all inconsistent, superseded or revoked receipts. Rechecking
    checks existing evidence without acquiring another outcome or assignment.
    """

    @abstractmethod
    def gaps(self, scope: Scope) -> tuple[int, ...]:
        """Obtain only absolute differences in the original stable roster."""

    @abstractmethod
    def read(self, scope: Scope, index: int) -> Orientation:
        """Resolve this pairing by the fixed source, without outcome feedback."""

    @abstractmethod
    def current(
        self,
        scope: Scope,
        gaps: tuple[int, ...],
        checks: tuple[Orientation, ...],
    ) -> bool:
        """Require one current source and unmodified answers for the entire cut."""


@dataclass(frozen=True, slots=True)
class Review:
    """Keep the original disposition and all acquired evidence for a private reader."""

    scope: Scope
    initial: Verdict
    checks: tuple[Orientation, ...]
    final: Verdict


def _check_cut(
    source: Custodian,
    scope: Scope,
    weights: tuple[int, ...],
    checks: tuple[Orientation, ...],
) -> None:
    """Reject the entire decision on a changed premise, even if it was decisive."""
    authorize(source, scope, "paired", Action.READ)
    for check in checks:
        authorize(source, scope, check.evidence.method, Action.READ)
    if source.current(scope, weights, checks) is not True:
        raise ValueError("Stale study or correspondence")


def _resolve(
    source: Custodian,
    scope: Scope,
    index: int,
    history: tuple[Orientation, ...],
) -> Orientation:
    """Request only the current index from the custodian of the original labels."""
    method = f"pair/{index}"
    authorize(source, scope, method, Action.READ)
    check = source.read(scope, index)
    require_exact_type(check, Orientation)
    require_exact_type(check.index, int)
    require_exact_type(check.sign, int)
    if check.index != index or check.sign not in (-1, 1):
        raise ValueError("Unexpected pair or orientation")
    evidence = check.evidence
    validate_evidence(
        scope, method, evidence, tuple(o.evidence for o in history)
    )
    if evidence.ancestors or evidence.roots != frozenset({scope.snapshot}):
        raise ValueError("Expected direct evidence from this study")
    return check


def _schedule(weights: tuple[int, ...], order: Order) -> list[int]:
    """Reduce the unresolved sum range maximally, or keep the source order."""
    indices = [i for i, weight in enumerate(weights) if weight]
    if order is Order.LARGEST:
        indices.sort(key=weights.__getitem__, reverse=True)
    return indices


def review(
    scope: Scope, source: Custodian, budget: int, order: Order
) -> Review:
    """Acquire direct correspondences until the complete test cannot change.

    Recompute from the current authorized cut on every invocation. No state
    or decision is reused following withdrawal. This private value does not
    authorize publication, which would require an atomic revision fence.

    Raises:
        ValueError: Invalid inputs, stale scope or a malformed observation.
        PermissionError: Access or release was denied at any step.
    """
    require_exact_type(budget, int)
    require_exact_type(order, Order)
    authorize(source, scope, "paired", Action.READ)
    weights = source.gaps(scope)
    rule = critical(weights)
    if not 0 <= budget <= len(weights):
        raise ValueError("Invalid pair budget")
    known, unseen = 0, sum(weights)
    initial = final = rule.decide(known, unseen)
    history: tuple[Orientation, ...] = ()
    _check_cut(source, scope, weights, history)
    for index in _schedule(weights, order)[:budget]:
        if final is not Verdict.ABSTAIN:
            break
        check = _resolve(source, scope, index, history)
        history += (check,)
        _check_cut(source, scope, weights, history)
        known += weights[index] * check.sign
        unseen -= weights[index]
        final = rule.decide(known, unseen)

    _check_cut(source, scope, weights, history)
    for check in history:
        authorize(source, scope, check.evidence.method, Action.RELEASE)
    authorize(source, scope, "paired", Action.RELEASE)
    return Review(scope, initial, history, final)
