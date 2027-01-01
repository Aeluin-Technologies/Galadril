"""Anytime evidence for fair assignments and protected allocation of observations.

The monitor consumes one ordered protocol at a time. It never identifies a
mechanism or interprets a non-crossing as evidence for absence. All design
and release checks belong to the caller. No state persists across studies.
"""

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import fsum, isfinite, log, log1p
from sys import float_info


class _Sensor:
    """Rank using only this prefix and bet before adding this assignment."""

    def __init__(self, mass: Fraction) -> None:
        self.mass = mass
        self._past: list[float] = []
        self._bins = [[0, 0] for _ in range(4)]

    def update(self, label: int, value: float) -> int:
        left = bisect_left(self._past, value)
        right = bisect_right(self._past, value)
        group = 2 * (left + right + 1) // (len(self._past) + 1)
        counts = self._bins[group]
        self.mass *= Fraction(2 * counts[label] + 1, sum(counts) + 1)
        counts[label] += 1
        self._past.insert(right, value)
        return group

    def contribution(self, total: Fraction) -> tuple[float, ...]:
        share = float(self.mass / total)
        return tuple(
            share * (one + 0.5) / (zero + one + 1) for zero, one in self._bins
        )


def _growth(probability: float) -> float:
    """KL from fair assignment, rounded down to zero for cancellation noise."""
    complement = 1 - probability
    return max(
        0.0,
        probability * log(2 * probability) + complement * log(2 * complement),
    )


class Monitor:
    """Exact mixture e-process for one to 64 channels and up to 1,400 draws.

    Pass an empty candidate tuple for uniform capital. Otherwise reserve half
    for a uniform hedge. Candidates must be unique in-range channel indices.
    The null requires a fresh fair bit conditional on the current vector and
    the past. Sensors can be arbitrarily dependent within the vector.
    """

    def __init__(self, width: int, candidates: tuple[int, ...]) -> None:
        if type(width) is not int or not 1 <= width <= 64:
            raise ValueError("Invalid response width")
        if len(set(candidates)) != len(candidates) or any(
            type(i) is not int or not 0 <= i < width for i in candidates
        ):
            raise ValueError("Invalid sensor indices")
        base = Fraction(1, 2 * width if candidates else width)
        self._sensors = tuple(
            _Sensor(
                base + Fraction(1, 2 * len(candidates))
                if i in candidates
                else base
            )
            for i in range(width)
        )
        self._patterns: Counter[tuple[int, ...]] = Counter()
        self._count = 0

    @property
    def wealth(self) -> Fraction:
        """Return the mixture capital without stopping or clipping."""
        return sum((sensor.mass for sensor in self._sensors), start=Fraction())

    def update(self, label: int, values: tuple[float, ...]) -> None:
        """Consume a complete response or refuse the entire row before mutation."""
        if type(label) is not int or label not in (0, 1) or self._count >= 1400:
            raise ValueError("Invalid assignment or observation limit exceeded")
        if len(values) != len(self._sensors) or not all(map(isfinite, values)):
            raise ValueError("Invalid response")
        pattern = tuple(
            sensor.update(label, value)
            for sensor, value in zip(self._sensors, values, strict=True)
        )
        self._patterns[pattern] += 1
        self._count += 1

    def priority(self, threshold: int) -> float:
        """Estimate log growth per remaining log distance for an open path.

        This extrapolates past joint bin frequencies. Rounding affects only
        the forecast. Crossing decisions use exact capital comparisons.
        """
        total = self.wealth
        if threshold <= total or threshold <= 1 or not self._count:
            raise ValueError("Expected observed, unresolved path")
        shares = tuple(sensor.contribution(total) for sensor in self._sensors)
        growth = fsum(
            multiplicity
            * _growth(
                fsum(
                    share[group]
                    for share, group in zip(shares, pattern, strict=True)
                )
            )
            for pattern, multiplicity in self._patterns.items()
        )
        gap = (threshold - total) / total
        if gap < 1:
            distance = max(float_info.min, log1p(float(gap)))
        else:
            distance = log(threshold * total.denominator) - log(total.numerator)
        return growth / (self._count * distance)


class Policy(StrEnum):
    """Use fixed blocks or recycle unused observations after first passage."""

    FIXED = "fixed"
    BALANCED = "balanced"
    FORECAST = "forecast"


@dataclass(frozen=True, slots=True)
class Step:
    """Only a current rejection and optional scheduling utility are visible."""

    rejected: bool
    priority: float

    def __post_init__(self) -> None:
        if (
            type(self.rejected) is not bool
            or not isfinite(self.priority)
            or self.priority < 0
        ):
            raise ValueError("Invalid scheduling update")


@dataclass(frozen=True, slots=True)
class Spend:
    """Actual observations consumed with the first crossing retained."""

    cost: int
    rejected: bool


@dataclass(slots=True)
class _Path:
    stream: Iterator[Step]
    cost: int = 0
    rejected: bool = False
    priority: float = 0.0
    exhausted: bool = False

    def advance(self) -> None:
        step = next(self.stream, None)
        if step is None:
            self.exhausted = True
            return
        self.cost += 1
        self.rejected |= step.rejected
        self.priority = step.priority


def allocate(
    streams: tuple[Iterator[Step], ...], block: int, policy: Policy
) -> tuple[Spend, ...]:
    """Protect every block decision before reassigning any residual budget.

    Caller order breaks ties. A stream exhaustion sentinel has no row cost.
    An incomplete baseline without early rejection is a protocol violation.
    """
    if (
        not streams
        or type(block) is not int
        or block <= 0
        or type(policy) is not Policy
    ):
        raise ValueError("Invalid allocation")
    paths = tuple(_Path(stream) for stream in streams)
    for path in paths:
        for _ in range(block):
            path.advance()
            if path.exhausted:
                raise ValueError("Incomplete baseline block")
            if policy != Policy.FIXED and path.rejected:
                break
    remaining = block * len(paths) - sum(path.cost for path in paths)
    while remaining:
        active = (
            path for path in paths if not path.rejected and not path.exhausted
        )
        selected = min(
            active,
            default=None,
            key=lambda path: (
                -path.priority if policy == Policy.FORECAST else 0.0,
                path.cost,
            ),
        )
        if selected is None:
            break
        selected.advance()
        if not selected.exhausted:
            remaining -= 1
    return tuple(Spend(path.cost, path.rejected) for path in paths)
