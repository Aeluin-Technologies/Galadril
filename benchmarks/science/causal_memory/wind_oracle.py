"""Independent exact first passages for the three frozen WIND mixtures."""

from functools import cache
from math import factorial, isfinite


@cache
def _fact(n: int) -> int:
    """Share factorials across bins with the same counts."""
    return factorial(n)


@cache
def _bin(a: int, b: int) -> int:
    """Return bin wealth scaled by 2**(a+b), an integer super Catalan number.

    The two odd double factorials divided by (a+b)! give unscaled wealth.
    Expanding both double factorials removes the common powers of two.
    """
    numerator = _fact(2 * a) * _fact(2 * b)
    denominator = _fact(a) * _fact(b) * _fact(a + b)
    scaled, remainder = divmod(numerator, denominator)
    if remainder:
        raise ArithmeticError("Nonintegral scaled bin wealth")
    return scaled


def verify(
    rows: tuple[tuple[int, tuple[float, ...]], ...],
    candidates: tuple[int, ...],
    lag: bool,
    passages: tuple[int | None, int | None, int | None],
) -> None:
    """Check first paid row at or above 3360, including censored paths.

    Candidate indices start at zero. Lag skips the first bet but charges
    the first row. No predictor observes a value beyond its own prefix.
    """
    size = len(candidates)
    if (
        not size
        or len(set(candidates)) != size
        or any(i not in range(11) for i in candidates)
        or len(rows) > 1400
        or any(
            y not in (0, 1) or len(xs) != 11 or not all(map(isfinite, xs))
            for y, xs in rows
        )
    ):
        raise ValueError("Invalid first-passage inputs")
    ordered: list[list[float]] = [[] for _ in range(11)]
    counts = [[[0, 0] for _ in range(4)] for _ in range(11)]
    first: list[int | None] = [None, None, None]
    offset = int(lag)
    for t in range(len(rows) - offset):
        assignment = rows[t + offset][0]
        wealth: list[int] = []
        for i, value in enumerate(rows[t][1]):
            history = ordered[i]
            less = sum(old < value for old in history)
            mid = 2 * less + history.count(value) + 1
            rank = 4 * mid // (2 * (t + 1))
            history.append(value)
            counts[i][rank][assignment] += 1
            scaled = 1
            for a, b in counts[i]:
                scaled *= _bin(a, b)
            wealth.append(scaled)

        # All mixtures share the denominator 22 * size * 2**(t+1).
        base = size * sum(wealth)
        mixtures = (
            2 * base,
            base + 11 * sum(wealth[i] for i in candidates),
            base + 11 * sum(wealth[(i + 1) % 11] for i in candidates),
        )
        threshold = (3360 * 22 * size) << (t + 1)
        for arm, capital in enumerate(mixtures):
            if first[arm] is None and capital >= threshold:
                first[arm] = t + offset + 1
        if None not in first:
            break
    if tuple(first) != passages:
        raise ArithmeticError("First passage or non-crossing mismatch")
