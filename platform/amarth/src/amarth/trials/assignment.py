"""Offline sensitivity of a fixed response contrast to latent assignments."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import frexp, fsum, isfinite, ldexp, ulp

type _Law = tuple[tuple[float, tuple[float, ...]], ...]
type _State = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class Sensitivity:
    """Mass without both groups and conditional moments on the remaining worlds.

    Mean and population variance are absent exactly when no world is supported.
    They describe assignment variability for fixed outcomes under the supplied
    law. Neither is an estimate of causal identification or sampling precision.
    """

    unsupported: float
    mean: float | None
    variance: float | None


def _number(value: float) -> bool:
    if type(value) is int:
        return abs(value) <= 2**53
    return type(value) is float and isfinite(value)


def _validate(law: _Law, outcomes: tuple[float, ...]) -> None:
    if (
        type(outcomes) is not tuple
        or not 2 <= len(outcomes) <= 24
        or not all(_number(y) for y in outcomes)
    ):
        raise ValueError("Expected 2 to 24 finite responses")
    if type(law) is not tuple or not 1 <= len(law) <= 109:
        raise ValueError("Expected 1 to 109 shared quality components")
    for component in law:
        if type(component) is not tuple or len(component) != 2:
            raise ValueError("Expected a weight and an assignment vector")
        weight, probabilities = component
        if not _number(weight) or not 0 <= weight <= 1:
            raise ValueError("Invalid quality weight")
        if (
            type(probabilities) is not tuple
            or len(probabilities) != len(outcomes)
            or not all(_number(p) and 0 <= p <= 1 for p in probabilities)
        ):
            raise ValueError("Invalid or misaligned assignment probabilities")
    if abs(fsum(w for w, _ in law) - 1) > 1e-12:
        raise ValueError("Quality weights must sum to one")


def _merge(
    a: float, u: float, first: float, b: float, v: float, second: float
) -> _State:
    """Pool conditional means and variances without subtracting raw moments."""
    if a == 0:
        return b, v, second
    if b == 0:
        return a, u, first
    mass = a + b
    left, right = a / mass, b / mass
    delta = v - u
    mean = u + right * delta if b <= a else v - left * delta
    variance = left * first + right * second + left * right * delta * delta
    return mass, mean, variance


def _counts(
    probabilities: tuple[float, ...], centered: tuple[float, ...]
) -> list[_State]:
    """Track mass, mean and variance of the exposed sum by exposure count."""
    states: list[_State] = [(1.0, 0.0, 0.0)]
    for p, y in zip(probabilities, centered, strict=True):
        states.append((0.0, 0.0, 0.0))
        if p == 0:
            continue
        # Descending count keeps both incoming states from the previous prefix.
        for m in range(len(states) - 1, 0, -1):
            a, u, first = states[m]
            b, v, second = states[m - 1]
            states[m] = _merge(a * (1 - p), u, first, b * p, v + y, second)
        states[0] = (states[0][0] * (1 - p), 0.0, 0.0)
    return states


def _represent(value: Fraction) -> float:
    result = float(value)
    if value and not result:
        raise ArithmeticError("Underflow in exact assignment calculation")
    return result


def _exact(law: _Law, outcomes: tuple[float, ...]) -> Sensitivity:
    """Retain integer raw moments for responses at risk of cancellation."""
    n = len(outcomes)
    unit = max(y.as_integer_ratio()[1] for y in outcomes)
    values = tuple(
        a * (unit // b) for a, b in (y.as_integer_ratio() for y in outcomes)
    )
    total = sum(values)
    centered = tuple(n * y - total for y in values)
    supported = first = second = Fraction()
    for weight, probabilities in law:
        if not weight:
            continue
        divisor = 1
        states = [(1, 0, 0)]
        for p, y in zip(probabilities, centered, strict=True):
            hit, base = p.as_integer_ratio()
            miss = base - hit
            divisor *= base
            states.append((0, 0, 0))
            # All count states share one denominator for this prefix. On a
            # hit, expand (sum + y)² before weighting the two branches.
            for m in range(len(states) - 1, 0, -1):
                a, u, r = states[m]
                b, v, s = states[m - 1]
                states[m] = (
                    miss * a + hit * b,
                    miss * u + hit * (v + b * y),
                    miss * r + hit * (s + y * (2 * v + b * y)),
                )
            states[0] = (miss * states[0][0], 0, 0)
        factor = Fraction(weight) / divisor
        for m in range(1, n):
            mass, linear, square = states[m]
            scale = unit * m * (n - m)
            supported += factor * mass
            first += factor * linear / scale
            second += factor * square / (scale * scale)
    if not supported:
        return Sensitivity(1.0, None, None)
    total_weight = sum((Fraction(w) for w, _ in law), Fraction())
    absent = _represent(1 - supported / total_weight)
    if absent == 1:
        raise ArithmeticError("Unrepresentable assignment support")
    mean = first / supported
    return Sensitivity(
        absent, _represent(mean), _represent(second / supported - mean * mean)
    )


def sensitivity(
    law: tuple[tuple[float, tuple[float, ...]], ...],
    outcomes: tuple[float, ...],
) -> Sensitivity:
    """Integrate the exposed minus unexposed mean contrast over a frozen law.

    Args:
        law: One to 109 shared quality components. Each supplies its mass and
            independent Bernoulli probabilities given that same quality. The
            weights must sum to one within 1e-12 and are normalized together.
            They must be fixed without the responses.
        outcomes: Two to 24 finite binary64 responses in the same booking
            order. Integers must lie in the exactly representable ±2**53 range.

    Returns:
        Unsupported probability and moments conditional on both groups being
        present. Both paths use O(K n²) arithmetic operations and O(n + K)
        states. Exact integer arithmetic costs more when outcome resolution
        is poor. The floating path does not guarantee relative precision
        for nearly cancelling contrasts.

    Raises:
        ValueError: Invalid dimensions, weights or numerical inputs.
        ArithmeticError: Floating-point range or resolution loses a support
            boundary or prevents a finite moment calculation.
    """
    _validate(law, outcomes)
    n = len(outcomes)
    levels = sorted(set(outcomes))
    # A numerical dispatch guard in response units, never a support cutoff.
    # Large offsets alone are harmless if the differences remain resolvable.
    resolution = 4 * n * ulp(levels[-1] - levels[0])
    if resolution > 1e-12 or any(
        b - a <= resolution for a, b in pairwise(levels)
    ):
        return _exact(law, outcomes)
    shifted = tuple(y - outcomes[0] for y in outcomes)
    # Scale by a power of two before squaring very small or large differences.
    exponent = frexp(max(map(abs, shifted)))[1]
    scaled = tuple(ldexp(y, -exponent) for y in shifted)
    offset = fsum(scaled) / n
    centered = tuple(y - offset for y in scaled)
    unsupported: list[float] = []
    can_fail = False
    can_overlap = False
    supported: _State = (0.0, 0.0, 0.0)
    for weight, probabilities in law:
        if weight == 0:
            continue
        low, high = min(probabilities), max(probabilities)
        can_fail |= low > 0 or high < 1
        can_overlap |= high > 0 and low < 1
        states = _counts(probabilities, centered)
        unsupported.append(weight * (states[0][0] + states[n][0]))
        for count in range(1, n):
            mass, mean, variance = states[count]
            if mass == 0:
                continue
            scale = n / (count * (n - count))
            supported = _merge(
                *supported,
                weight * mass,
                mean * scale,
                variance * scale * scale,
            )
    total, mean, variance = supported
    absent = fsum(unsupported)
    if not can_overlap:
        return Sensitivity(1.0, None, None)
    probability = absent / (absent + total)
    if probability >= 1 or (can_fail and probability == 0):
        raise ArithmeticError("Unrepresentable assignment support")
    result = ldexp(mean, exponent)
    spread = ldexp(variance, 2 * exponent)
    if (variance and not spread) or (mean and not result):
        raise ArithmeticError("Underflow in assignment moments")
    return Sensitivity(probability, result, spread)
