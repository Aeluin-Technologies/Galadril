"""Point and quantile errors with explicit predictive interval calibration."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import hypot, isfinite, sqrt
from statistics import fmean


@dataclass(frozen=True)
class Interval:
    """Inclusive coverage, signed calibration gap and mean interval width."""

    nominal: float
    empirical: float
    gap: float
    width: float


@dataclass(frozen=True)
class Forecast:
    """One channel, one horizon and one predeclared evaluation slice."""

    n: int
    mae: float
    rmse: float
    interval: Interval | None


def _check(values: Sequence[float], size: int) -> None:
    if not size or len(values) != size or not all(map(isfinite, values)):
        raise ValueError("Expected complete aligned finite points")


def _differences(
    truth: Sequence[float], predicted: Sequence[float]
) -> list[float]:
    _check(truth, len(truth))
    _check(predicted, len(truth))
    errors = [a - b for a, b in zip(truth, predicted, strict=True)]
    _check(errors, len(truth))
    return errors


def _calibration(
    truth: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    coverage: float,
) -> Interval:
    _check(lower, len(truth))
    _check(upper, len(truth))
    widths = _differences(upper, lower)
    if min(widths) < 0 or not 0 < coverage < 1:
        raise ValueError("Invalid predictive interval")
    empirical = fmean(
        lo <= y <= hi for lo, y, hi in zip(lower, truth, upper, strict=True)
    )
    return Interval(coverage, empirical, empirical - coverage, fmean(widths))


def forecast(
    truth: Sequence[float],
    predicted: Sequence[float],
    *,
    lower: Sequence[float] | None = None,
    upper: Sequence[float] | None = None,
    coverage: float | None = None,
) -> Forecast:
    """Compute point diagnostics and optional interval diagnostics on the same cases."""
    errors = _differences(truth, predicted)
    interval = None
    if lower is not None or upper is not None or coverage is not None:
        if lower is None or upper is None or coverage is None:
            raise ValueError("Incomplete interval")
        interval = _calibration(truth, lower, upper, coverage)
    scale = sqrt(len(errors))
    return Forecast(
        len(errors),
        fmean(map(abs, errors)),
        hypot(*(e / scale for e in errors)),
        interval,
    )


def pinball(
    truth: Sequence[float], predicted: Sequence[float], quantile: float
) -> float:
    """Return mean asymmetric loss for a single declared conditional quantile."""
    if not 0 < quantile < 1:
        raise ValueError("Expected an interior quantile")
    return fmean(
        (quantile if e >= 0 else quantile - 1) * e
        for e in _differences(truth, predicted)
    )
