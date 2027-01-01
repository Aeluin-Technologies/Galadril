"""Run a bounded offline investigation through caller-authorized capabilities.

The host binds a single authenticated read cut, complete history, response
likelihoods and provider registrations to the caller. It must attest that
the model is applicable and evidence families are conditionally independent.
This module cannot authenticate attestations, transact or issue live requests.
"""

from dataclasses import dataclass, replace
from typing import Protocol

from amarth.knowledge.acquisition import (
    History,
    Offer,
    Problem,
    Review,
    evaluate,
)
from amarth.reassessment.authority import (
    Action,
    Authority,
    Evidence,
    Scope,
    authorize,
    require_identifier,
    validate_evidence,
)


@dataclass(frozen=True, slots=True, repr=False)
class Baseline:
    """Autonomous model with no optional offers and its verified input roots."""

    model: Problem
    evidence: Evidence


@dataclass(frozen=True, slots=True, repr=False)
class Menu:
    """Authorized pre-answer contract bound to the exact problem release."""

    scope: Scope
    method: str
    offers: tuple[Offer, ...]


@dataclass(frozen=True, slots=True, repr=False)
class Answer:
    """One authenticated reading, bound by the host to the offered terms."""

    offer: Offer
    value: bool
    evidence: Evidence


class Host(Protocol):
    """Access only the specified tenant, estimand, revision and snapshot.

    A read refusal or outage raises. A missing capability offers nothing.
    Answer digests must cover the exact offer and response. The host owns
    idempotency, privacy accounting and cancellation of any paid operation.
    """

    def initial(self, scope: Scope) -> Baseline:
        """Read the authorized, pre-acquisition Amarth analysis."""
        ...

    def describe(self, scope: Scope, method: str) -> Menu:
        """Return the attested menu without consuming any observation."""
        ...

    def observe(self, scope: Scope, method: str, offer: Offer) -> Answer:
        """Supply precisely one authorized reading for this question."""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class Step:
    """Keep the original plan, evidence and revised uncertainty together."""

    before: Review
    reading: Answer
    after: Review


@dataclass(frozen=True, slots=True, repr=False)
class Trace:
    """Scope-limited result. Invalidate in full on any dependency withdrawal."""

    baseline: Evidence
    initial: Review
    menus: tuple[Menu, ...]
    steps: tuple[Step, ...]
    final: Review


def _check(
    scope: Scope, methods: tuple[str, ...], authority: Authority
) -> None:
    for name in ("amarth", *methods):
        authorize(authority, scope, name, Action.READ)
        authorize(authority, scope, name, Action.RELEASE)


def _menus(
    scope: Scope, methods: tuple[str, ...], authority: Authority, host: Host
) -> tuple[Menu, ...]:
    if type(methods) is not tuple or len(methods) > 32:
        raise ValueError("Invalid capability roster")
    result: list[Menu] = []
    seen = {"amarth"}
    for method in methods:
        require_identifier(method)
        if method in seen:
            raise ValueError("Duplicate registration")
        seen.add(method)
        if authority.permits(scope, method, Action.READ) is not True:
            continue
        if authority.permits(scope, method, Action.RELEASE) is not True:
            continue
        menu = host.describe(scope, method)
        if (
            type(menu) is not Menu
            or type(menu.scope) is not Scope
            or menu.scope != scope
            or menu.method != method
            or type(menu.offers) is not tuple
            or len(menu.offers) > 128
        ):
            raise ValueError("Unbound acquisition menu")
        result.append(menu)
    return tuple(result)


def investigate(
    scope: Scope, methods: tuple[str, ...], authority: Authority, host: Host
) -> Trace:
    """Replan after each optional reading without pooling repeated evidence.

    Args:
        scope: One current authorized release. Never reuse across revisions.
        methods: Public registered provider names, not confidential metadata.
        authority: Caller-bound decisions, refreshed at transfer and release.
        host: Source of admitted contracts and full authenticated provenance.

    Returns:
        The prior and every revision. Unavailable capabilities add no evidence.

    Raises:
        PermissionError: Current access is lost. No trace may be released.
        ValueError: Invalid contract, contradiction or overlapping lineage.
            Propagate provider failures. Never retry a paid read here.
    """
    _check(scope, (), authority)
    base = host.initial(scope)
    if (
        type(base) is not Baseline
        or type(base.model) is not Problem
        or base.model.offers
    ):
        raise ValueError("Expected autonomous baseline")
    validate_evidence(scope, "amarth", base.evidence, ())
    initial = evaluate(base.model)
    menus = _menus(scope, methods, authority, host)
    admitted = tuple(m.method for m in menus)
    _check(scope, admitted, authority)
    model = replace(
        base.model, offers=tuple(o for m in menus for o in m.offers)
    )
    before = evaluate(model)
    options = {o.key: (m.method, o) for m in menus for o in m.offers}
    steps: list[Step] = []
    evidence = (base.evidence,)
    history: History = ()
    while before.next_key is not None:
        method, offer = options[before.next_key]
        _check(scope, admitted, authority)
        answer = host.observe(scope, method, offer)
        _check(scope, admitted, authority)
        if (
            type(answer) is not Answer
            or type(answer.offer) is not Offer
            or answer.offer != offer
            or type(answer.value) is not bool
        ):
            raise ValueError("Unbound reading")
        if not validate_evidence(scope, method, answer.evidence, evidence):
            raise ValueError(
                "Evidence shares inputs with an earlier conclusion"
            )
        evidence += (answer.evidence,)
        history += ((offer.key, answer.value),)
        after = evaluate(model, history)
        steps.append(Step(before, replace(answer, offer=offer), after))
        before = after
    _check(scope, admitted, authority)
    return Trace(base.evidence, initial, menus, tuple(steps), before)
