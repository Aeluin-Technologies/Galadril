"""Exact expected allocation of a common budget of unit-cost reviews."""

from fractions import Fraction


def review_shares(
    gains: tuple[Fraction | None, ...], capacity: int
) -> tuple[Fraction, ...]:
    """Maximize total predicted gain, breaking boundary ties symmetrically.

    The caller must supply one already authorized batch with comparable
    additive utility, identical tariffs and no interference across cases.
    A missing estimate is ineligible. Exchanging a lower gain for a higher
    one cannot reduce utility. At the boundary, draw the remaining seats
    uniformly without replacement. Marginals are for evaluation only.
    Independent Bernoulli draws from them would not respect the hard cap.

    Args:
        gains: Estimated per-case improvements in a common bounded score.
        capacity: Maximum number of reviews for this roster.

    Returns:
        Exact inclusion probabilities in the original order. No permission
        to invoke a provider or to combine its output with prior evidence.

    Raises:
        ValueError: Invalid capacity, oversized roster or unbounded gain.
    """
    if (
        type(gains) is not tuple
        or type(capacity) is not int
        or not 0 <= capacity <= len(gains) <= 4096
    ):
        raise ValueError("Invalid review roster")
    positive: list[Fraction] = []
    for value in gains:
        if value is None:
            continue
        if (
            type(value) is not Fraction
            or value.denominator.bit_length() > 128
            or not -1 <= value <= 1
        ):
            raise ValueError("Expected a bounded utility difference")
        if value > 0:
            positive.append(value)
    seats = min(capacity, len(positive))
    if not seats:
        return (Fraction(),) * len(gains)
    boundary = sorted(positive, reverse=True)[seats - 1]
    above = sum(g > boundary for g in positive)
    share = Fraction(seats - above, positive.count(boundary))
    return tuple(
        share if g == boundary else Fraction(g is not None and g > boundary)
        for g in gains
    )
