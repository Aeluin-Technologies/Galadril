"""Private post-outcome bounds. No result from here may enter a forecast."""

from fractions import Fraction

from amarth.knowledge.triage import review_counts

from science.causrca_eval.opportunity_oracle import check_promotions
from science.causrca_eval.triage_score import Ranking, Shares, merit

type Totals = tuple[Fraction, Fraction, Fraction]


def ceilings(
    actual: Ranking,
    initial: Ranking,
    parents: frozenset[str],
    advised: Ranking,
) -> tuple[Ranking, Ranking]:
    """Bound AP@3 by selective stable promotion and then any permutation.

    Keeping only true parents can move hits earlier or leave them in
    place. The second ceiling moves every available hit to the front.
    Fail on a different promotion operator or an inconsistent optimum.
    """
    if tuple(sorted(initial, key=lambda x: x not in parents)) != advised:
        raise ValueError("Unexpected graph ranking")
    hits = parents.intersection(actual)
    promoted = tuple(sorted(initial, key=lambda x: x not in hits))
    reordered = tuple(sorted(initial, key=lambda x: x not in actual))
    best = merit(actual, promoted)
    possible = Fraction(
        min(3, len(set(actual).intersection(initial))), min(3, len(actual))
    )
    if (
        not max(merit(actual, initial), merit(actual, advised))
        <= best
        <= possible
        <= 1
    ):
        raise ArithmeticError("Inconsistent ranking bounds")
    check_promotions(actual, initial, parents, best)
    if merit(actual, reordered) != possible:
        raise ArithmeticError("Unattained permutation ceiling")
    return promoted, reordered


def _optimum(values: Shares, law: Shares) -> Fraction:
    """Integrate the sorted prefix sums, including forced negative seats."""
    total = top = Fraction()
    for value, mass in zip(sorted(values, reverse=True), law[1:], strict=True):
        top += value
        total += top * mass
    return total


def conditional(
    shares: Shares,
    members: tuple[bool, ...],
    strata: tuple[int, ...],
    gains: Shares,
) -> Totals:
    """Compute expected total AP gain preserving the realized local budget.

    The first two inputs describe the whole lottery. The last two are
    aligned eligible members only. Return uniform, best stratum ordering
    and best individual ordering. A seat in a uniformly sampled stratum
    has expected gain equal to that stratum's empirical mean.
    """
    if (
        not 0 < sum(members) == len(strata) == len(gains)
        or any(k not in (1, 2) for k in strata)
        or any(not -1 <= g <= 1 for g in gains)
    ):
        raise ValueError("Invalid review cell")
    law = review_counts(shares, members)
    mass = sum(
        (p for p, use in zip(shares, members, strict=True) if use), Fraction()
    )
    cells: dict[int, Fraction] = {}
    for k in set(strata):
        cell = tuple(g for x, g in zip(strata, gains, strict=True) if x == k)
        cells[k] = sum(cell, Fraction()) / len(cell)
    uniform = mass * sum(gains, Fraction()) / len(gains)
    grouped = _optimum(tuple(cells[k] for k in strata), law)
    individual = _optimum(gains, law)
    if not uniform <= grouped <= individual:
        raise ArithmeticError("Inconsistent conditional optima")
    return uniform, grouped, individual
