"""One-way likelihood sensitivity to independent historical measurements."""

from math import fsum, prod

from science.registers.support import validate_law
from science.registers.triads import EDGES, STATES

HISTORY_SIZE = 48
_ALPHABETS = (8, 16, 32)
_BASE = 0.2
type Counts = tuple[tuple[int, ...], ...]


def rates(agreements: Counts) -> tuple[float, ...]:
    """Estimate three edge redraw rates from the disjoint 48-booking history.

    Requires a half-match prior per edge and uniform independent fields.
    Each count is a number of agreements on one alphabet. Reject a partial
    census. The constrained estimate is conditional on the specified design.
    """
    if len(agreements) != 3 or any(
        len(row) != 3
        or any(type(c) is not int or not 0 <= c <= HISTORY_SIZE for c in row)
        for row in agreements
    ):
        raise ValueError("Incomplete history")
    scale = HISTORY_SIZE * fsum(1 - 1 / k for k in _ALPHABETS)
    return tuple(
        min(0.99, max(0.01, 2 * (3 * HISTORY_SIZE - sum(row)) / scale - 1))
        for row in agreements
    )


def _factor(bits: tuple[int, ...], rate: float) -> float:
    return prod(
        (k * (1 - rate) + rate) / (k * (1 - _BASE) + _BASE)
        if bit
        else rate / _BASE
        for bit, k in zip(bits, _ALPHABETS, strict=True)
    )


def adjust(
    original: tuple[float, ...],
    bits: tuple[int, ...],
    damage: tuple[float, ...],
) -> tuple[float, ...]:
    """Transport a complete synthetic LI triad law to fixed historical rates.

    The ratio replaces the stable measurement contribution only. Distinct
    edges must use disjoint observations. This conditional calculation has
    no access to responses, labels or resolver mutation. Reject malformed
    inputs and any loss of positive support.
    """
    validate_law(original)
    if (
        len(bits) != 9
        or any(type(b) is not int or b not in (0, 1) for b in bits)
        or len(damage) != 3
        or any(not 0.01 <= d <= 0.99 for d in damage)
    ):
        raise ValueError("Unregistered measurement change")
    if all(d == _BASE for d in damage):
        return original
    factors = tuple(
        _factor(bits[3 * i : 3 * i + 3], d) for i, d in enumerate(damage)
    )
    masses = tuple(
        mass
        * prod(
            factor
            for (a, b), factor in zip(EDGES, factors, strict=True)
            if state[a] == state[b]
        )
        for mass, state in zip(original, STATES, strict=True)
    )
    total = fsum(masses)
    result = tuple(m / total for m in masses)
    validate_law(result)
    return result
