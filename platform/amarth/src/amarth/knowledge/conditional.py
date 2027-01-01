"""Exact lower expectations given a transcript of uncertain observations."""

from fractions import Fraction

from amarth.knowledge.acquisition import (
    Distribution,
    validate_prior,
    validate_rates,
)

_ZERO = Fraction()


def _minimum(
    prior: Distribution, contamination: Fraction, values: Distribution
) -> Fraction:
    nominal = sum((p * x for p, x in zip(prior, values, strict=True)), _ZERO)
    return (1 - contamination) * nominal + contamination * min(values)


def lower_gain(
    prior: Distribution,
    contamination: Fraction,
    low: Distribution,
    high: Distribution,
    gains: Distribution,
) -> Fraction | None:
    """Minimize the conditional expectation over the original ambiguity set.

    Args:
        prior: Nominal release weights, before any observation.
        contamination: Fraction assigned to an arbitrary distribution.
        low: Lower history likelihoods per original world.
        high: Upper history likelihoods in the same order.
        gains: Signed conditional gains per world, already minimized over
            the next reading. The last three vectors are internal results
            of bounded rational computations, not raw provider inputs.

    Returns:
        The exact minimum, or None if some law cannot support the history.

    Raises:
        ValueError: Invalid prior, contamination, vector or history interval.
    """
    validate_prior(prior)
    n = len(prior)
    validate_rates((contamination,), 1)
    for vector in (low, high, gains):
        if (
            type(vector) is not tuple
            or len(vector) != n
            or any(type(x) is not Fraction for x in vector)
        ):
            raise ValueError("Expected exact per-world values")
    rows = tuple(zip(low, high, gains, strict=True))
    if any(not 0 <= a <= b <= 1 for a, b, _ in rows):
        raise ValueError("Invalid history likelihood")
    if _minimum(prior, contamination, low) == 0:
        return None
    if low == high == (Fraction(1),) * n:
        return _minimum(prior, contamination, gains)

    # The minimum of numerator - x * denominator decreases strictly.
    # Bisect only at actual gains, never on a floating-point tolerance.
    levels = sorted(gains)
    left, right = 0, len(levels) - 1
    while left < right:
        middle = (left + right) // 2
        x = levels[middle]
        delta = tuple((g - x) * (b if g < x else a) for a, b, g in rows)
        sign = _minimum(prior, contamination, delta)
        if not sign:
            return x
        if sign < 0:
            right = middle
        else:
            left = middle + 1

    # The root lies in the interval ending at levels[left]. At a breakpoint
    # either endpoint works. The worst contaminating vertex may still vary.
    likelihoods = tuple(b if g < levels[left] else a for a, b, g in rows)
    mass = tuple(
        (1 - contamination) * p * t
        for p, t in zip(prior, likelihoods, strict=True)
    )
    base = sum(mass, _ZERO)
    numerator = sum((w * g for w, g in zip(mass, gains, strict=True)), _ZERO)
    return min(
        (numerator + contamination * t * g) / (base + contamination * t)
        for t, g in zip(likelihoods, gains, strict=True)
    )
