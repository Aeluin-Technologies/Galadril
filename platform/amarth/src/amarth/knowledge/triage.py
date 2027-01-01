"""Exact expected allocation of a common budget of unit-cost reviews."""

from fractions import Fraction
from math import comb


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


def review_counts(
    shares: tuple[Fraction, ...], members: tuple[bool, ...]
) -> tuple[Fraction, ...]:
    """Recover the exact subgroup count law for a review_shares lottery.

    The caller must retain the original one-boundary draw without
    replacement. Marginals alone do not identify a general joint design.
    Use only within one authorized roster. This computes a distribution,
    never a decision about whom to review.

    Args:
        shares: Sealed inclusion probabilities in original order.
        members: Membership indicators on the same roster.

    Returns:
        Probabilities indexed by the number of subgroup reviews, including
        impossible counts. Always-selected members shift a hypergeometric
        draw over the seats remaining among the tied cases.

    Raises:
        ValueError: Invalid roster or inconsistent single-boundary design.
    """
    if (
        type(shares) is not tuple
        or type(members) is not tuple
        or not len(shares) == len(members) <= 4096
    ):
        raise ValueError("Invalid review panel")
    certain = tied = inside = 0
    boundary = Fraction()
    for share, member in zip(shares, members, strict=True):
        if (
            type(member) is not bool
            or type(share) is not Fraction
            or share.denominator > len(shares)
            or not 0 <= share <= 1
        ):
            raise ValueError("Invalid inclusion probability or membership")
        if share == 1:
            certain += member
        elif share:
            if boundary and share != boundary:
                raise ValueError("Multiple distinct tie probabilities")
            boundary = share
            tied += 1
            inside += member
    seats = boundary * tied
    if seats.denominator != 1:
        raise ValueError("Nonintegral tie budget")
    count = seats.numerator
    draws = comb(tied, count)
    law = [Fraction()] * (sum(members) + 1)
    for k in range(max(0, count - (tied - inside)), min(inside, count) + 1):
        law[certain + k] = Fraction(
            comb(inside, k) * comb(tied - inside, count - k), draws
        )
    return tuple(law)
