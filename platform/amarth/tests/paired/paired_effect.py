"""Offline inference for twelve independent randomized pair orientations."""

from dataclasses import dataclass
from math import erfc, isfinite, log, log1p, pi, sqrt
from statistics import NormalDist

import numpy as np
from numpy.typing import NDArray

type _Vector = NDArray[np.float64]
_PAIRS = 12
_PRECISION = 0.25 + _PAIRS
_SD = 1 / sqrt(_PRECISION)
_TAIL = 0.025
_Z = NormalDist().inv_cdf(_TAIL)


@dataclass(frozen=True, slots=True)
class Estimate:
    """Posterior mean, equal-tail 95% limits and probability of positive effect."""

    mean: float
    lower: float
    upper: float
    positive: float


def _finite(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _check(values: tuple[float, ...]) -> None:
    if type(values) is not tuple or len(values) != _PAIRS:
        raise ValueError("Expected exactly twelve paired values")


def _mixture(
    q: tuple[float, ...], differences: tuple[float, ...], eta: float
) -> tuple[_Vector, _Vector]:
    """Expand legal orientations, integrating the powered likelihood before mixing."""
    scores = np.zeros(1, dtype=np.float64)
    log_mass = np.zeros(1, dtype=np.float64)
    for p, d in zip(q, differences, strict=True):
        if p == 0 or p == 1:
            scores += d if p == 1 else -d
        else:
            scores = np.concatenate((scores - d, scores + d))
            log_mass = np.concatenate((log_mass + log1p(-p), log_mass + log(p)))
    # Subtract the largest squared score before adding log priors so equal
    # extreme scores retain their relative orientation probabilities.
    evidence: _Vector = np.square(scores)
    evidence -= float(evidence.max())
    log_mass += (0.5 * eta * eta / (0.25 + _PAIRS * eta)) * evidence
    mass = np.exp(log_mass - log_mass.max())
    return scores / _PRECISION, mass / mass.sum()


def _probability(x: _Vector, w: _Vector) -> float:
    """Compute a weighted sum of standard normal CDFs."""
    scaled = x * (-1 / sqrt(2))
    cdf = np.fromiter(map(erfc, scaled), dtype=np.float64, count=x.size)
    return 0.5 * float(w @ cdf)


def _lower(means: _Vector, w: _Vector, mean: float) -> float:
    """Invert the mixture CDF with bracketed Newton steps and bisection fallback."""
    left = float(means.min()) + _SD * _Z
    right = float(means.max()) + _SD * _Z
    if left == right:
        return left
    variance = _SD**2 + float(w @ np.square(means - mean))
    point = min(right, max(left, mean + _Z * sqrt(variance)))
    for _step in range(96):
        z = (point - means) / _SD
        residual = _probability(z, w) - _TAIL
        if residual == 0:
            return point
        if residual < 0:
            left = point
        else:
            right = point
        if right - left <= 1e-13:
            return (left + right) / 2
        density = float(w @ np.exp(-0.5 * np.square(z))) / (_SD * sqrt(2 * pi))
        if density > 0 and _step < 32:
            delta = residual / density
            if abs(delta) < 1e-13:
                return point
            candidate = point - delta
            if left < candidate < right:
                point = candidate
                continue
        point = (left + right) / 2
    raise ArithmeticError("Paired effect quantile failed to converge")


def estimate(
    q: tuple[float, ...], differences: tuple[float, ...], eta: float
) -> Estimate:
    """Summarize a paired normal effect under cut, partial or full feedback.

    Args:
        q: Independent pre-outcome probabilities of assignment on the left.
        differences: Left minus right responses with unit noise variance.
        eta: Influence on assignment weights only, in 0, 0.5 or 1.

    Returns:
        The normal mixture for a common effect with prior variance four.
        All conditionals use the full likelihood. No identities are updated.

    Raises:
        ValueError: Invalid inputs or an unrepresentable scale.
        ArithmeticError: Failure of numerical inversion.
    """
    _check(q)
    _check(differences)
    if not _finite(eta) or eta not in (0.0, 0.5, 1.0):
        raise ValueError("Unregistered influence parameter")
    if not all(_finite(p) and 0 <= p <= 1 for p in q):
        raise ValueError("Invalid pair probability")
    if not all(_finite(d) for d in differences):
        raise ValueError("Invalid pair difference")
    with np.errstate(over="raise", invalid="raise", under="ignore"):
        try:
            means, w = _mixture(q, differences, eta)
            mean = float(w @ means)
            positive = _probability(means / _SD, w)
            lower = _lower(means, w, mean)
            upper = -_lower(-means, w, -mean)
            if not lower < upper:
                raise ValueError("Unrepresentable effect interval")
            return Estimate(mean, lower, upper, min(1.0, positive))
        except FloatingPointError as error:
            raise ValueError("Unrepresentable paired effect scale") from error
