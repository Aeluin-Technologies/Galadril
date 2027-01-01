"""Exact inclusive tails of a paired signed sum with fixed integer endpoints."""

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from importlib.metadata import version

import numpy as np
from numpy.typing import NDArray
from scipy.stats import permutation_test


class Verdict(Enum):
    """A fixed test's disposition or lack of a definitive decision."""

    REFUTED = "refuted"
    NOT_REFUTED = "not_refuted"
    ABSTAIN = "abstain"


@dataclass(frozen=True, slots=True)
class Boundary:
    """Largest non-rejecting attainable absolute total, with ties included."""

    last: int
    distribution: str

    def decide(self, known: int, unseen: int) -> Verdict:
        """Withhold a decision until every remaining orientation agrees."""
        if abs(known) - unseen > self.last:
            return Verdict.REFUTED
        if abs(known) + unseen <= self.last:
            return Verdict.NOT_REFUTED
        return Verdict.ABSTAIN


def _reference_size(weights: tuple[int, ...]) -> int:
    """Bound enumeration and require exact representation of all signed totals."""
    if type(weights) is not tuple or not 2 <= len(weights) <= 18:
        raise ValueError("Unbounded paired study")
    if (
        any(type(w) is not int or w < 0 for w in weights)
        or sum(weights) >= 2**53
    ):
        raise ValueError(
            "Expected bounded, exactly representable integer ticks"
        )
    return 1 << len(weights)


def critical(weights: tuple[int, ...]) -> Boundary:
    """Invert the inclusive 1/20 tail of the official paired null distribution.

    The sorted absolute sum at zero-based index N - floor(N/20) - 1
    still has more than N/20 sums at least as large. Any strictly larger
    sum has at most floor(N/20) such sums. Multiplicities include zeroes.

    Raises:
        ValueError: Invalid size, units, provider version or null support.
    """
    n = _reference_size(weights)
    if version("scipy") != "1.18.1":
        raise ValueError("Unreviewed randomization provider")
    sample = permutation_test(
        (np.asarray(weights, dtype=np.float64),),
        np.sum,
        permutation_type="samples",
        alternative="two-sided",
        vectorized=True,
        n_resamples=n,
        batch=1024,
    )
    sums = sample.null_distribution
    if sums.shape != (n,) or not np.isfinite(sums).all():
        raise ValueError("Invalid reference size")
    values: NDArray[np.float64] = np.sort(np.abs(sums))
    if values[-1] != sum(weights):
        raise ValueError("Missing complete assignment")
    return Boundary(
        int(values.item(n - n // 20 - 1)),
        sha256(values.astype(">i8").tobytes()).hexdigest(),
    )
