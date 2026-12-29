"""Grader-only distribution of the six-check estimator on a fixed panel.

All assignments are required for exhaustive grading. The forecast must be
sealed before this calculation. No scores or forecasts are updated here.
"""

from dataclasses import dataclass
from itertools import chain, combinations
from math import comb, fsum, isclose, isfinite
from statistics import fmean, variance

import numpy as np
from science.cooperation.audits.design import Verification, residuals

_SIZE = 24
_CHECKS = 6
# One immutable byte per position. Keep multiplicity even for repeated values.
_SUBSETS = np.frombuffer(
    bytes(chain.from_iterable(combinations(range(_SIZE), _CHECKS))),
    dtype=np.uint8,
).reshape(comb(_SIZE, _CHECKS), _CHECKS)


@dataclass(frozen=True, slots=True)
class Risk:
    """Uniform subset moments conditional on all realized panel values.

    Variance is the population variance over the complete sample space.
    Both losses compare a subset estimate with the supplied structural
    effect. Only capped clips each squared error at one before averaging.
    """

    mean: float
    variance: float
    mse: float
    capped: float


def _finite(value: object) -> bool:
    """Reject booleans, coercions and values outside binary64 range."""
    return (type(value) is float or type(value) is int) and isfinite(value)


def _baseline(scores: tuple[float, ...], outcomes: tuple[float, ...]) -> float:
    """Use only the original forecast and observed responses before sampling."""
    center = fmean(outcomes)
    return (
        4
        * fsum(
            (p - 0.5) * (y - center)
            for p, y in zip(scores, outcomes, strict=True)
        )
        / (_SIZE - 1)
    )


def _enumerate(
    terms: tuple[float, ...], baseline: float, effect: float
) -> Risk:
    """Add only the six sampled correction terms to each common baseline."""
    corrections = np.take(np.asarray(terms, dtype=np.float64), _SUBSETS)
    values = corrections.mean(axis=1) + baseline
    errors = np.square(values - effect)
    return Risk(
        float(values.mean()),
        float(values.var(ddof=0)),
        float(errors.mean()),
        float(np.minimum(errors, 1.0).mean()),
    )


def risk(
    scores: tuple[float, ...],
    outcomes: tuple[float, ...],
    assignments: tuple[int, ...],
    effect: float,
) -> Risk:
    """Average over all 134,596 equally likely sets of verified positions.

    Args:
        scores: Frozen probabilities in roster order, including ties.
        outcomes: The 24 finite responses in the same order.
        assignments: The complete binary allocation, available to grading only.
        effect: Finite structural target for the two squared losses.

    Returns:
        Design moments at fixed assignments and responses. These omit
        variation from generating a new panel or refitting a forecast.

    Raises:
        ValueError: If the panel is invalid or arithmetic is nonfinite.
        ArithmeticError: If exhaustive moments disagree with the finite
            population identities by more than 1e-10 in absolute value.
    """
    try:
        if (
            any(
                type(v) is not tuple or len(v) != _SIZE
                for v in (scores, outcomes, assignments)
            )
            or not all(_finite(p) and 0 <= p <= 1 for p in scores)
            or not all(map(_finite, outcomes))
            or not _finite(effect)
        ):
            raise ValueError("Invalid six-check grading panel")
        baseline = _baseline(scores, outcomes)
        checks = tuple(Verification(i, z) for i, z in enumerate(assignments))
        terms = residuals(scores, outcomes, checks)
        if not all(map(isfinite, terms)):
            raise ValueError("Nonfinite six-check correction")
        with np.errstate(over="raise", invalid="raise"):
            result = _enumerate(terms, baseline, effect)

        target = fmean(residuals((0.5,) * _SIZE, outcomes, checks))
        expected = (1 - _CHECKS / _SIZE) * variance(terms) / _CHECKS
        expected_mse = expected + (target - effect) ** 2
    except (OverflowError, FloatingPointError) as error:
        raise ValueError("Unrepresentable six-check risk") from error
    if not all(
        map(isfinite, (result.mean, result.variance, result.mse, result.capped))
    ):
        raise ValueError("Nonfinite six-check risk")
    if (
        not isclose(result.mean, target, rel_tol=0, abs_tol=1e-10)
        or not isclose(result.variance, expected, rel_tol=0, abs_tol=1e-10)
        or not isclose(result.mse, expected_mse, rel_tol=0, abs_tol=1e-10)
    ):
        raise ArithmeticError(
            "Exhaustive risk violates finite-population moments"
        )
    return result
