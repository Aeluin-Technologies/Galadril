"""Private synthetic effect diagnostics at one frozen scale and nominal level."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from statistics import fmean

from science.metrics import forecast
from science.metrics.relations import aligned_units


@dataclass(frozen=True, slots=True)
class Point:
    """Frozen estimate and finite ordered sampling interval."""

    estimate: float
    lower: float
    upper: float

    def __post_init__(self) -> None:
        if (
            not all(map(isfinite, (self.lower, self.upper, self.estimate)))
            or self.lower > self.upper
        ):
            raise ValueError("Invalid point or interval")


@dataclass(frozen=True, slots=True)
class Effects:
    """Conditional errors and separately accounted unsupported or absent claims."""

    scored: int
    missed: int
    unsupported: int
    bias: float | None
    mae: float | None
    rmse: float | None
    coverage: float | None
    width: float | None


def effects(
    truth: Mapping[str, float | None],
    sealed: Mapping[str, Point | None],
    nominal: float = 0.95,
) -> Effects:
    """Use None for verified nonidentification or a withheld point, respectively."""
    aligned_units(truth, sealed)
    if not 0 < nominal < 1:
        raise ValueError("Invalid level")
    supported: list[float] = []
    points: list[Point] = []
    unsupported = missed = 0
    for key in sorted(truth):
        target, point = truth[key], sealed[key]
        if target is None:
            unsupported += point is not None
        elif not isfinite(target):
            raise ValueError("Nonfinite target")
        elif point is None:
            missed += 1
        else:
            supported.append(target)
            points.append(point)
    if not points:
        return Effects(0, missed, unsupported, None, None, None, None, None)
    estimates = [p.estimate for p in points]
    stats = forecast(
        supported,
        estimates,
        lower=[p.lower for p in points],
        upper=[p.upper for p in points],
        coverage=nominal,
    )
    interval = stats.interval
    if interval is None:
        raise ValueError("Missing interval")
    bias = fmean(p - y for p, y in zip(estimates, supported, strict=True))
    return Effects(
        len(points),
        missed,
        unsupported,
        bias,
        stats.mae,
        stats.rmse,
        interval.empirical,
        interval.width,
    )
