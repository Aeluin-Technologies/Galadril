"""Validate nominal LinearDML intervals without constructing uncertainty."""

from collections.abc import Buffer
from math import isclose, isfinite
from typing import Protocol, TypeIs, runtime_checkable

import numpy as np
from structlog.stdlib import get_logger

type Matrix = np.ndarray[tuple[int, ...], np.dtype[np.float64]]
type Bounds = tuple[float, float]
type PointIntervals = tuple[tuple[float, Bounds | None], ...]

logger = get_logger(__name__)


@runtime_checkable
class _PointProvider(Protocol):
    def effect(self, X: Matrix, *, T0: int, T1: int) -> object: ...

    def effect_interval(
        self, X: Matrix, *, T0: int, T1: int, alpha: float
    ) -> object: ...


def validate_points(points: tuple[float, ...]) -> None:
    """Bound provider calls and prevent ambiguous point keys before fitting."""
    if (
        not isinstance(points, tuple)
        or len(points) > 16
        or any(type(x) is not float or not isfinite(x) for x in points)
        or len(set(points)) != len(points)
    ):
        raise ValueError("interval_modifiers requires up to 16 distinct floats")


def floating_result(raw: object) -> Matrix:
    """Check masks and dtype before coercion can erase either."""
    if np.ma.isMaskedArray(raw):
        raise ValueError("Masked inference result")
    if type(raw) is float:
        return np.asarray(raw, dtype=np.float64)
    if isinstance(raw, Buffer) and memoryview(raw).format in ("d", "f", "e"):
        return np.asarray(memoryview(raw), dtype=np.float64)
    raise TypeError("Expected floating-point inference result")


def scalar(raw: object, *, pointwise: bool = False) -> float:
    """Retain the sample axis for a prediction on exactly one modifier."""
    values = floating_result(raw)
    shapes = ((1,), (1, 1)) if pointwise else ((), (1,))
    if values.shape not in shapes or not np.isfinite(values).all():
        raise ValueError("Expected one finite scalar for the contrast")
    return float(values.item())


def _bounds(raw: object) -> TypeIs[tuple[object, object]]:
    return isinstance(raw, tuple) and len(raw) == 2


def checked_bounds(
    bounds: object, effect: float, *, pointwise: bool = False
) -> Bounds | None:
    """The pinned normal interval must be centered at the same contrast."""
    if not _bounds(bounds):
        return None
    lower = scalar(bounds[0], pointwise=pointwise)
    upper = scalar(bounds[1], pointwise=pointwise)
    if not lower < effect < upper:
        return None
    center = 0.5 * lower + 0.5 * upper
    if not isclose(center, effect, rel_tol=1e-12, abs_tol=1e-10):
        return None
    return lower, upper


def _point_interval(
    fitted: _PointProvider, point: float, expected: float
) -> Bounds | None:
    """Check the official prediction against the observed linear surface."""
    try:
        x = np.array([[point]], dtype=np.float64)
        effect = scalar(fitted.effect(x, T0=0, T1=1), pointwise=True)
        if not isclose(effect, expected, rel_tol=1e-12, abs_tol=1e-10):
            return None
        bounds = fitted.effect_interval(
            np.array([[point]], dtype=np.float64), T0=0, T1=1, alpha=0.05
        )
        return checked_bounds(bounds, effect, pointwise=True)
    except Exception as error:
        logger.warning(
            "failed_to_extract_point_interval", error_type=type(error).__name__
        )
        return None


def point_intervals(
    fitted: object,
    points: tuple[float, ...],
    *,
    modifier: Matrix,
    treatment: Matrix,
    ate: float,
    slope: float,
    repeated: bool,
) -> PointIntervals:
    """Query each admitted point independently under binary randomization.

    Repeated levels require observations in both arms. With distinct continuous
    values the intersecting ranges exclude extrapolation beyond either arm.
    They cannot establish local density, rule out internal gaps, or establish
    population positivity. Inference relies on the declared design.
    """
    control = modifier[treatment == 0]
    treated = modifier[treatment == 1]
    if (
        not isinstance(fitted, _PointProvider)
        or control.size < 2
        or treated.size < 2
    ):
        return tuple((x, None) for x in points)
    low = max(float(control.min()), float(treated.min()))
    high = min(float(control.max()), float(treated.max()))
    center = float(modifier.mean())

    def supported(x: float) -> bool:
        if repeated:
            return x in control and x in treated
        return low <= x <= high

    return tuple(
        (
            x,
            _point_interval(fitted, x, ate + slope * (x - center))
            if supported(x)
            else None,
        )
        for x in points
    )
