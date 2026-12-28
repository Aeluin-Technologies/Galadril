"""Measure omitted exposure mass in the independent triad development design."""

import re
from dataclasses import dataclass
from math import fsum, isclose, prod

_LIMIT = 128
type _Weights = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Coverage:
    """Distinct exposure masks and the fitted probability outside their union."""

    masks: tuple[int, ...]
    omitted: float


@dataclass(frozen=True, slots=True)
class Projection:
    """Original support, equal distinct-table budget and full slot budget."""

    sampled: Coverage
    matched: Coverage
    ranked: Coverage


def validate_law(law: tuple[float, ...]) -> None:
    """Require full normalized support over the five registered states."""
    if (
        len(law) != 5
        or any(not 0 < p < 1 for p in law)
        or not isclose(fsum(law), 1.0, abs_tol=1e-12, rel_tol=0)
    ):
        raise ValueError("Expected five positive normalized triad masses")


def _weights(law: tuple[float, ...]) -> _Weights:
    validate_law(law)
    ratios = tuple(p.as_integer_ratio() for p in law)
    # Binary denominators are powers of two. Use exact integer comparisons
    # to keep true ties stable even for infrequent assignments.
    scale = max(d for _, d in ratios)
    masses = tuple(n * (scale // d) for n, d in ratios)
    return sum(masses[2:]), sum(masses[:2])


def _rank(weights: tuple[_Weights, ...]) -> tuple[int, ...]:
    prefixes = [(1, 0)]
    for i, pair in enumerate(weights):
        # A dropped prefix stays behind 128 others under any common suffix.
        extensions = (
            (mass * factor, mask | (bit << i))
            for mass, mask in prefixes
            for bit, factor in enumerate(pair)
        )
        prefixes = sorted(extensions, key=lambda x: (-x[0], x[1]))[:_LIMIT]
    return tuple(mask for _, mask in prefixes)


def project(
    laws: tuple[tuple[float, ...], ...], draws: tuple[str, ...]
) -> Projection:
    """Compare support under the fixed model for disjoint, independent bookings.

    Each row supplies the exhaustive LI masses in 000, 001, 010, 011, 012
    order and the matching 128 whole-state codes. The caller must bind the
    two streams and verify their provenance. The binary projection retains
    only receipt ownership. Shared stochastic parameters or cross-booking
    identities invalidate this factorization. Raise ValueError on bad inputs.
    """
    if (
        not 1 <= len(laws) <= 24
        or len(laws) != len(draws)
        or any(not re.fullmatch(r"[0-4]{128}", row) for row in draws)
    ):
        raise ValueError("Incomplete independent triad panel")
    sampled = tuple(
        dict.fromkeys(
            sum(int(row[j] in "01") << i for i, row in enumerate(draws))
            for j in range(_LIMIT)
        )
    )
    weights = tuple(_weights(law) for law in laws)
    total = prod(sum(pair) for pair in weights)
    ranked = _rank(weights)

    def coverage(masks: tuple[int, ...]) -> Coverage:
        retained = sum(
            prod(pair[(mask >> i) & 1] for i, pair in enumerate(weights))
            for mask in masks
        )
        return Coverage(masks, (total - retained) / total)

    return Projection(
        coverage(sampled), coverage(ranked[: len(sampled)]), coverage(ranked)
    )
