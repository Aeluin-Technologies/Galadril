"""Independent finite enumerations for ranking and allocation ceilings."""

from collections import Counter
from fractions import Fraction
from itertools import combinations
from math import comb


def check_promotions(
    actual: tuple[str, ...],
    initial: tuple[str, ...],
    parents: frozenset[str],
    ceiling: Fraction,
) -> None:
    """Check exact AP@3 after every stable promotion of up to three parents."""
    relevant = frozenset(actual)
    if len(relevant) != len(actual) or len(set(initial)) != len(initial):
        raise ArithmeticError("Duplicate ranking or reference entry")
    candidates = tuple(name for name in initial if name in parents)
    best = Fraction()
    for size in range(min(3, len(candidates)) + 1):
        for promoted in combinations(candidates, size):
            order = promoted + tuple(
                name for name in initial if name not in promoted
            )
            hits = 0
            score = Fraction()
            for rank, name in enumerate(order[:3], start=1):
                if name in relevant:
                    hits += 1
                    score += Fraction(hits, rank)
            if actual:
                best = max(best, score / min(3, len(actual)))
    if best != ceiling:
        raise ArithmeticError("Incorrect promotion ceiling")


def check_seats(
    shares: tuple[Fraction, ...],
    systems: tuple[str, ...],
    strata: tuple[int, ...],
    gains: tuple[Fraction, ...],
    totals: dict[str, tuple[Fraction, Fraction, Fraction]],
) -> None:
    """Verify three expected total gains at each realized system seat count."""
    if not (len(shares) == len(systems) == len(strata) == len(gains) == 14):
        raise ArithmeticError("Invalid panel dimensions")
    if any(not 0 <= share <= 1 for share in shares):
        raise ArithmeticError("Invalid seat share")
    fixed = {i for i, share in enumerate(shares) if share == 1}
    tied = tuple(i for i, share in enumerate(shares) if 0 < share < 1)
    seats = sum((shares[i] for i in tied), Fraction())
    if seats.denominator != 1 or len({shares[i] for i in tied}) > 1:
        raise ArithmeticError("Inconsistent uniform tie draw")

    # Linearity allows retaining each system's seat histogram separately.
    draws = comb(len(tied), seats.numerator)
    if set(totals) != set(systems):
        raise ArithmeticError("Incomplete subsystems")
    for system in sorted(set(systems)):
        expected = [Fraction(), Fraction(), Fraction()]
        members = tuple(i for i, name in enumerate(systems) if name == system)
        histogram = Counter(
            len(fixed.union(draw).intersection(members))
            for draw in combinations(tied, seats.numerator)
        )
        for count, frequency in histogram.items():
            # A sorted multiset of labels encodes the entire stratum count
            # vector. Every subset within that vector is equally probable.
            sizes: Counter[tuple[int, ...]] = Counter()
            sums: dict[tuple[int, ...], Fraction] = {}
            values: list[Fraction] = []
            for subset in combinations(members, count):
                key = tuple(sorted(strata[i] for i in subset))
                value = sum((gains[i] for i in subset), Fraction())
                sizes[key] += 1
                sums[key] = sums.get(key, Fraction()) + value
                values.append(value)
            weight = Fraction(frequency, draws)
            expected[0] += weight * sum(values, Fraction()) / len(values)
            expected[1] += weight * max(sums[k] / sizes[k] for k in sizes)
            expected[2] += weight * max(values)
        if tuple(expected) != totals[system]:
            raise ArithmeticError("Incorrect expected allocation totals")
