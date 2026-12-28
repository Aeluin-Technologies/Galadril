"""Simultaneous risk-difference intervals for one fixed randomized study."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import version
from itertools import product
from typing import Protocol, runtime_checkable


@runtime_checkable
class _Interval(Protocol):
    @property
    def low(self) -> object: ...
    @property
    def high(self) -> object: ...


@runtime_checkable
class _Binomial(Protocol):
    def proportion_ci(
        self, *, method: str, confidence_level: float
    ) -> object: ...


@runtime_checkable
class _Stats(Protocol):
    def binomtest(self, k: int, n: int) -> object: ...


@dataclass(frozen=True, slots=True)
class Estimate:
    """One probability or contrast and its simultaneous confidence bounds."""

    point: float
    low: float
    high: float

    def difference(self, reference: Estimate) -> Estimate:
        """Project the common rectangular confidence set onto a difference."""
        return Estimate(
            self.point - reference.point,
            self.low - reference.high,
            self.high - reference.low,
        )


def probability(events: int, units: int) -> Estimate:
    """Allocate one of five equal shares of the 5% family error budget.

    Raises:
        ValueError: The counts, provider or numerical result are invalid.
    """
    if not 0 <= events <= units or not 1 <= units <= 8192:
        raise ValueError("Invalid binary counts")
    stats = import_module("scipy.stats")
    if version("scipy") != "1.18.1" or not isinstance(stats, _Stats):
        raise ValueError("Unsupported binomial provider")
    result = stats.binomtest(events, units)
    if not isinstance(result, _Binomial):
        raise ValueError("Missing proportion inference")
    interval = result.proportion_ci(method="exact", confidence_level=0.99)
    if not isinstance(interval, _Interval):
        raise ValueError("Missing proportion interval")
    low, high = interval.low, interval.high
    point = events / units
    if not (
        isinstance(low, float)
        and isinstance(high, float)
        and 0 <= low <= point <= high <= 1
    ):
        raise ValueError("Invalid probability interval")
    return Estimate(point, low, high)


def standardized(q: Estimate, absent: Estimate, present: Estimate) -> Estimate:
    """Average treated risks over the control mediator distribution.

    The mixture is affine in each coordinate separately, so its extrema
    on a rectangular region occur at vertices, including under reversal.
    """
    corners = [
        (1 - p) * a + p * b
        for p, a, b in product(
            (q.low, q.high),
            (absent.low, absent.high),
            (present.low, present.high),
        )
    ]
    point = (1 - q.point) * absent.point + q.point * present.point
    return Estimate(point, min(corners), max(corners))
