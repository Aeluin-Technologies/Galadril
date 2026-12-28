"""Custodian-only evidence and scoring independent of fitted providers."""

import json
from dataclasses import dataclass
from hashlib import sha256
from math import fsum, isclose, isfinite

from science.allocation.panel import Panel


@dataclass(frozen=True, slots=True, repr=False)
class Truth:
    """Private assignments, structural contrast and aligned paired outcomes."""

    assignments: tuple[int, ...]
    effect: float
    profile: str
    recipients: tuple[int, ...]
    potential: tuple[tuple[float, float], ...]
    collider: str
    panel_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class Trial:
    """Custodian record. Only the visible projection may leave the grader."""

    visible: Panel
    truth: Truth


def fingerprint(value: Panel | Truth | Trial) -> str:
    """Hash the complete ordered, finite record with a type-specific domain."""
    payload: tuple[object, ...]
    if isinstance(value, Panel):
        rosters = [
            [
                [(pair.alias, pair.intake, pair.receipt) for pair in row]
                for row in source
            ]
            for source in value.sources
        ]
        payload = (
            "panel",
            value.layout,
            rosters,
            value.responses,
            value.audits,
            value.baselines,
        )
    elif isinstance(value, Truth):
        payload = (
            "truth",
            value.assignments,
            value.effect,
            value.profile,
            value.recipients,
            value.potential,
            value.collider,
            value.panel_digest,
        )
    else:
        payload = (
            "trial",
            fingerprint(value.visible),
            fingerprint(value.truth),
        )
    wire = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    return sha256(b"split-allocation/v1\x00" + wire).hexdigest()


def _verify(truth: Truth) -> None:
    if len(truth.assignments) != 24 or not isfinite(truth.effect):
        raise ValueError("Invalid trial roster or effect")
    for z, recipient, (before, after) in zip(
        truth.assignments, truth.recipients, truth.potential, strict=True
    ):
        if recipient not in (0, 1) or z != int(recipient == 0):
            raise ValueError("Assignment differs from allocation")
        if not isclose(after - before, truth.effect, rel_tol=0, abs_tol=1e-12):
            raise ValueError("Counterfactual contrast differs from effect")


def oracle_contrast(trial: Trial) -> float | None:
    """Check alignment and return the oracle sample contrast when supported."""
    truth = trial.truth
    _verify(truth)
    if truth.panel_digest != fingerprint(trial.visible):
        raise ValueError("Wrong panel for allocation")
    treated: list[float] = []
    controls: list[float] = []
    for y, z, (y0, y1) in zip(
        trial.visible.responses, truth.assignments, truth.potential, strict=True
    ):
        if y != (y1 if z else y0):
            raise ValueError("Factual outcome disagrees with allocation")
        (treated if z else controls).append(y)
    if not treated or not controls:
        return None
    return fsum(treated) / len(treated) - fsum(controls) / len(controls)


def grade(truth: Truth, estimate: float | None) -> float:
    """Score unit-scale squared loss against the structural effect.

    Charge a missing or invalid answer the full loss. The harness must retain
    its separate status. Inconsistent grading evidence fails the entire run.
    """
    _verify(truth)
    if estimate is None or not isfinite(estimate):
        return 1.0
    return min(1.0, abs(estimate - truth.effect)) ** 2
