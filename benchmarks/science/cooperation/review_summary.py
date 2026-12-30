"""Summarize one sealed simulation population after all fits are complete.

No profile, assignment truth, outcome or damage assessment may feed back into
the policy. Welch coverage here probes a naive interval conditional on the
reconstructed labels. Its standard error omits allocation uncertainty.
"""

from abc import abstractmethod
from collections import Counter
from importlib import import_module
from math import isclose, isfinite, sqrt
from statistics import fmean, variance
from typing import Protocol, runtime_checkable

from science.cooperation.factorial import ARMS, contrasts
from science.cooperation.review_metrics import evaluate
from science.cooperation.seal import NAMES
from science.cooperation.statistics.quality import Record
from science.registers.decisions import choice, contrast

_PROFILES = ("stable", "stale", "ambiguous", "near_exact", "comparable")
_NAMES = (*NAMES, "selective", "flat_fallback")


@runtime_checkable
class _Student(Protocol):
    @abstractmethod
    def ppf(self, q: float, df: float) -> object:
        """Compute a Student quantile."""


@runtime_checkable
class _Stats(Protocol):
    @property
    @abstractmethod
    def t(self) -> object:
        """Return the Student reference distribution."""


def _answered(row: Record) -> bool:
    return row.estimate is not None and isfinite(row.estimate)


def _correct(row: Record) -> bool:
    """Check unique nearest truth for the simulation loss audit."""
    value = row.estimate
    if value is None or not isfinite(value):
        return False
    return abs(value) < 0.5 if row.effect == 0 else value * row.effect > 0.5


def _profile(
    indices: list[int], reference: list[Record], chosen: list[Record]
) -> dict[str, object]:
    gains = [reference[i].loss - chosen[i].loss for i in indices]
    protected = [i for i in indices if _correct(reference[i])]
    harmed = sum(not _correct(chosen[i]) for i in protected)
    return {
        "environments": len(indices),
        "loss_gain": fmean(gains) if gains else None,
        "loss_improved": sum(v > 0 for v in gains),
        "loss_worsened": sum(v < 0 for v in gains),
        "initially_correct": len(protected),
        "harmed": harmed,
        "harm_rate": harmed / len(protected) if protected else None,
    }


def _factorial(arms: dict[str, list[Record]]) -> dict[str, float]:
    blocks = [
        contrasts({name: arms[name][i].loss for name in ARMS})
        for i in range(len(arms["A"]))
    ]
    return {key: fmean(b[key] for b in blocks) for key in blocks[0]}


def _radius(
    student: _Student, treated: list[float], control: list[float]
) -> float | None:
    """Avoid squaring unscaled variance components in the Welch denominator."""
    n, m = len(treated), len(control)
    a, b = variance(treated) / n, variance(control) / m
    total = a + b
    if not isfinite(total):
        raise ValueError("Nonfinite variance")
    if total == 0:
        return None
    df = 1.0 / ((a / total) ** 2 / (n - 1) + (b / total) ** 2 / (m - 1))
    critical = student.ppf(0.975, df)
    if not isinstance(critical, float) or not 0 < critical < float("inf"):
        raise ValueError("Invalid Student quantile")
    width = float(critical) * sqrt(total)
    if not isfinite(2 * width):
        raise ValueError("Nonfinite interval width")
    return width


def _interval(
    student: _Student, row: Record, outcomes: tuple[float, ...]
) -> tuple[bool, float] | str:
    """Replay the registered estimator's assignment and absolute tolerance."""
    if row.scores is None:
        if _answered(row):
            raise ValueError("Unscored estimate")
        return "missing_scores"
    labels = tuple(choice(score) for score in row.scores)
    center = contrast(labels, outcomes)
    if center is None:
        if _answered(row):
            raise ValueError("Estimate without allocation support")
        return "ties" if None in labels else "no_overlap"
    if row.estimate is None or not isfinite(row.estimate):
        return "unanswered"
    if not isclose(center, row.estimate, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError("Estimate inconsistent with reconstructed groups")
    return _welch_coverage(student, row, outcomes, labels, center)


def _welch_coverage(
    student: _Student,
    row: Record,
    outcomes: tuple[float, ...],
    labels: tuple[int | None, ...],
    center: float,
) -> tuple[bool, float] | str:
    """Measure coverage only after validating the reconstructed contrast."""
    treated = [y for z, y in zip(labels, outcomes, strict=True) if z == 1]
    control = [y for z, y in zip(labels, outcomes, strict=True) if z == 0]
    if min(len(treated), len(control)) < 2:
        return "singleton"
    radius = _radius(student, treated, control)
    if radius is None:
        return "zero_variance"
    return abs(center - row.effect) <= radius, 2 * radius


def _coverage(
    student: _Student,
    rows: list[Record],
    responses: tuple[tuple[float, ...], ...],
) -> dict[str, object]:
    missing: Counter[str] = Counter()
    widths: list[float] = []
    covered = 0
    for row, outcomes in zip(rows, responses, strict=True):
        result = _interval(student, row, outcomes)
        if isinstance(result, str):
            missing[result] += 1
        else:
            hit, width = result
            covered += int(hit)
            widths.append(width)
    return {
        "eligible": len(rows),
        "available": len(widths),
        "unavailable": dict(sorted(missing.items())),
        "covered": covered,
        "conditional_coverage": covered / len(widths) if widths else None,
        "mean_width": fmean(widths) if widths else None,
    }


def _validate_fallback(
    base: Record, challenge: Record, fallback: Record
) -> None:
    """Require the sealed fallback to preserve the supported policy record."""
    expected = challenge if _answered(challenge) else base
    if (
        fallback.status != expected.status
        or fallback.scores != expected.scores
        or (_answered(fallback) or _answered(expected))
        and fallback.estimate != expected.estimate
    ):
        raise ValueError("Invalid flat fallback")


def _validate(
    arms: dict[str, list[Record]],
    profiles: tuple[str, ...],
    responses: tuple[tuple[float, ...], ...],
) -> None:
    if set(arms) != set(_NAMES):
        raise ValueError("Incomplete or unexpected policy roster")
    for profile, outcomes, base, challenge, fallback in zip(
        profiles,
        responses,
        arms["A"],
        arms["challenge"],
        arms["flat_fallback"],
        strict=True,
    ):
        if profile not in _PROFILES:
            raise ValueError("Unregistered profile")
        if len(outcomes) != len(base.assignments) or any(
            isinstance(y, bool) or not isfinite(y) for y in outcomes
        ):
            raise ValueError("Invalid ordered responses")
        _validate_fallback(base, challenge, fallback)


def summarize(
    arms: dict[str, list[Record]],
    profiles: tuple[str, ...],
    responses: tuple[tuple[float, ...], ...],
) -> dict[str, object]:
    """Evaluate the sealed selective policy against A and every control.

    Args:
        arms: All NAMES plus selective and flat_fallback. The caller verifies
            source IDs, ordering and policy provenance before grading. The
            fallback uses a finite challenge estimate when available, else A.
        profiles: Registered environment labels in the authenticated order.
        responses: Complete observed outcomes in that same order, aligned
            within each environment to its booking roster.

    Returns:
        Paired evaluation plus descriptive profile gains and harms against
        A, factorial success contrasts on the original eight cells, and
        two-sided 95% Welch coverage against structural truth. Coverage is
        conditional on finite responses from the estimator and a calculable
        interval. Refusals remain in the primary loss. Missing intervals
        are counted by reason. No independent replication, causal coverage
        guarantee or additional primary comparison is implied.

    Raises:
        ValueError: Unmatched panels, invalid responses, unsupported claims
            or numerical failure.
        TypeError: Required SciPy quantile interface unavailable.
    """
    _validate(arms, profiles, responses)
    result = evaluate(arms, baseline="A", selected="selective")
    stats = import_module("scipy.stats")
    if not isinstance(stats, _Stats):
        raise TypeError("Unavailable Student distribution")
    student = stats.t
    if not isinstance(student, _Student):
        raise TypeError("Unavailable Student quantile")
    return {
        **result,
        "profiles": {
            name: _profile(
                [i for i, profile in enumerate(profiles) if profile == name],
                arms["A"],
                arms["selective"],
            )
            for name in _PROFILES
        },
        "factorial": _factorial(arms),
        "welch": {
            name: _coverage(student, arms[name], responses) for name in _NAMES
        },
    }
