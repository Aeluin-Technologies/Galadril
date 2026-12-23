"""Reject missing, reordered or irregular evidence before numerical fitting."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from math import isfinite

import numpy as np
from numpy.typing import NDArray

from science.contracts import Observation

Matrix = NDArray[np.float64]


def _clock(timestamps: Sequence[str]) -> Decimal | timedelta:
    try:
        ticks = [Decimal(text) for text in timestamps]
    except InvalidOperation:
        dates = [datetime.fromisoformat(text) for text in timestamps]
        if len({date.utcoffset() for date in dates}) != 1:
            raise ValueError("Mixed clock offsets") from None
        delta = dates[1] - dates[0]
        if delta <= timedelta(0) or any(
            date - dates[0] != i * delta for i, date in enumerate(dates)
        ):
            raise ValueError("Irregular calendar sampling") from None
        return delta
    if any(
        not tick.is_finite() or not -24 <= tick.adjusted() <= 20
        for tick in ticks
    ):
        raise ValueError("Invalid clock")
    with localcontext() as context:
        context.prec = 200
        step = ticks[1] - ticks[0]
        if step <= 0 or any(
            tick != ticks[0] + i * step for i, tick in enumerate(ticks)
        ):
            raise ValueError("Irregular numeric sampling")
        return step


def matrix(
    rows: Sequence[Observation], minimum: int
) -> tuple[tuple[str, ...], Matrix, Decimal | timedelta]:
    """Project one regular record into a dense matrix without imputing it."""
    if not minimum <= len(rows) <= 100_000:
        raise ValueError("Window outside the benchmark sample budget")
    names = tuple(key for key, _ in rows[0].values)
    if not 1 <= len(names) <= 32 or len(set(names)) != len(names):
        raise ValueError("Expected 1 to 32 distinct channels")
    cadence = _clock([row.timestamp for row in rows])
    values = np.empty((len(rows), len(names)), dtype=np.float64)
    for i, row in enumerate(rows):
        if (
            row.index != rows[0].index + i
            or tuple(k for k, _ in row.values) != names
        ):
            raise ValueError("Discontinuous samples or inconsistent channels")
        for j, (_, text) in enumerate(row.values):
            try:
                value = float(text)
            except ValueError:
                raise ValueError("Expected complete numeric cells") from None
            if not isfinite(value):
                raise ValueError("Nonfinite value")
            values[i, j] = value
    return names, values, cadence
