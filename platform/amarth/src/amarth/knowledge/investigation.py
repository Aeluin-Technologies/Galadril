"""Run a bounded offline investigation through caller-authorized capabilities.

The host binds a single authenticated read cut, complete history, response
likelihoods and provider registrations to the caller. It must attest that
the model is applicable and evidence families are conditionally independent.
This module cannot authenticate attestations, transact or issue live requests.
"""

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Protocol

from amarth.knowledge.acquisition import (
    History,
    Offer,
    Problem,
    Review,
    evaluate,
    validate_menu,
    validate_rates,
)
from amarth.knowledge.diagnosis import Assessment, Interval, diagnose
from amarth.knowledge.pair import Plan, validate_loss
from amarth.knowledge.pair import plan as plan_pair
from amarth.reassessment.authority import (
    Action,
    Authority,
    Evidence,
    Scope,
    authorize,
    require_digest,
    require_identifier,
    validate_evidence,
)


@dataclass(frozen=True, slots=True, repr=False)
class Baseline:
    """Autonomous model with no optional offers and its verified input roots."""

    model: Problem
    evidence: Evidence


@dataclass(frozen=True, slots=True, repr=False)
class Diagnostic:
    """Optional precommitted loss contract bound to the autonomous result.

    The host must authenticate the entire objective, including contamination,
    omitted target and world order, before admitting this release.
    """

    scope: Scope
    baseline_digest: str
    contamination: Fraction
    outside: int | None = None


@dataclass(frozen=True, slots=True, repr=False)
class TwoStep:
    """Precommitted nominal objective on one release, at most two readings.

    The host binds this contract and prices to the baseline before disclosure.
    None selects Brier. A positive abstention loss selects unit-error risk.
    Only point likelihoods on the same release are eligible. These may model
    noisy answers and do not establish calibration in a new environment.
    """

    scope: Scope
    baseline_digest: str
    abstention: Fraction | None


@dataclass(frozen=True, slots=True, repr=False)
class Calibration:
    """A jointly attested instrument menu with a complete lineage.

    The host binds the evidence digest to every offer, bound and baseline
    digest, with the same authority as the provider. Calibration is a model
    assumption, never a new independent observation.
    """

    baseline_digest: str
    evidence: Evidence
    intervals: tuple[Interval, ...]


@dataclass(frozen=True, slots=True, repr=False)
class Menu:
    """Authorized pre-answer contract bound to the exact problem release."""

    scope: Scope
    method: str
    offers: tuple[Offer, ...]
    calibration: Calibration | None = None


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
    diagnostic: Diagnostic | None = None
    checks: tuple[Assessment, ...] = ()
    two_step: TwoStep | None = None
    plans: tuple[Plan, ...] = ()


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
            or type(menu.method) is not str
            or menu.method != method
            or type(menu.offers) is not tuple
            or len(menu.offers) > 128
        ):
            raise ValueError("Unbound acquisition menu")
        result.append(menu)
    return tuple(result)


def _calibrations(
    scope: Scope, baseline: Evidence, menus: tuple[Menu, ...]
) -> tuple[tuple[Interval, ...], tuple[Evidence, ...]]:
    evidence = (baseline,)
    intervals: list[Interval] = []
    for menu in menus:
        calibration = menu.calibration
        if calibration is None:
            continue
        if (
            type(calibration) is not Calibration
            or type(calibration.intervals) is not tuple
        ):
            raise ValueError("Malformed calibration")
        require_digest(calibration.baseline_digest)
        if calibration.baseline_digest != baseline.digest or len(
            calibration.intervals
        ) != len(menu.offers):
            raise ValueError("Stale or incomplete calibration")
        if not validate_evidence(
            scope, menu.method, calibration.evidence, evidence
        ):
            raise ValueError("Calibration shares previous inputs")
        for interval, offer in zip(
            calibration.intervals, menu.offers, strict=True
        ):
            if type(interval) is not Interval or type(offer) is not Offer:
                raise ValueError("Invalid attested offer")
            interval.validate(offer)
            intervals.append(interval)
        evidence += (calibration.evidence,)
    return tuple(intervals), evidence


def investigate(
    scope: Scope,
    methods: tuple[str, ...],
    authority: Authority,
    host: Host,
    *,
    diagnostic: Diagnostic | None = None,
    two_step: TwoStep | None = None,
) -> Trace:
    """Replan after each optional reading without pooling repeated evidence.

    Args:
        scope: One current authorized release. Never reuse across revisions.
        methods: Public registered provider names, not confidential metadata.
        authority: Caller-bound decisions, refreshed at transfer and release.
        host: Source of admitted contracts and full authenticated provenance.
        diagnostic: Optional decision-first contract. Missing instrument
            bounds exclude a question from this profile only. Any supplied
            calibration becomes a dependency in either mode, even on a
            rejected offer. Its withdrawal invalidates the entire trace.
        two_step: Separate point-model contract. Never relax a diagnostic
            envelope by combining the two modes. Preserve every plan, even
            the final stop. Re-authorize between the conditional readings.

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
    if two_step is not None:
        if (
            diagnostic is not None
            or type(two_step) is not TwoStep
            or type(two_step.scope) is not Scope
            or two_step.scope != scope
        ):
            raise ValueError("Invalid or conflicting two-step contract")
        require_digest(two_step.baseline_digest)
        if two_step.baseline_digest != base.evidence.digest:
            raise ValueError("Stale two-step contract")
        validate_loss(two_step.abstention)
    if diagnostic is not None:
        if (
            type(diagnostic) is not Diagnostic
            or type(diagnostic.scope) is not Scope
        ):
            raise ValueError("Invalid diagnostic contract")
        validate_rates((diagnostic.contamination,), 1)
        if diagnostic.outside is not None and (
            type(diagnostic.outside) is not int
            or diagnostic.outside not in base.model.targets
        ):
            raise ValueError("Invalid diagnostic target")
        require_digest(diagnostic.baseline_digest)
        if (
            diagnostic.scope != scope
            or diagnostic.baseline_digest != base.evidence.digest
        ):
            raise ValueError("Unbound diagnostic contract")
    menus = _menus(scope, methods, authority, host)
    admitted = tuple(m.method for m in menus)
    _check(scope, admitted, authority)
    model = replace(
        base.model, offers=tuple(o for m in menus for o in m.offers)
    )
    # Provider-local caps do not bound the combined world by offer matrix.
    validate_menu(model)
    intervals, evidence = _calibrations(scope, base.evidence, menus)
    if two_step is not None:
        points = {i.key for i in intervals if i.lower == i.upper}
        model = replace(
            model, offers=tuple(o for o in model.offers if o.key in points)
        )
    checks: list[Assessment] = []
    plans: list[Plan] = []

    def plan(prefix: History) -> Review:
        if two_step is not None:
            decision = plan_pair(model, prefix, abstention=two_step.abstention)
            plans.append(decision)
            return decision.review
        if diagnostic is None:
            return evaluate(model, prefix)
        assessment = diagnose(
            model,
            prefix,
            intervals,
            diagnostic.contamination,
            diagnostic.outside,
        )
        checks.append(assessment)
        return assessment.review

    before = plan(())
    options = {o.key: (m.method, o) for m in menus for o in m.offers}
    steps: list[Step] = []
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
        after = plan(history)
        steps.append(Step(before, replace(answer, offer=offer), after))
        before = after
    _check(scope, admitted, authority)
    return Trace(
        base.evidence,
        initial,
        menus,
        tuple(steps),
        before,
        diagnostic,
        tuple(checks),
        two_step,
        tuple(plans),
    )
