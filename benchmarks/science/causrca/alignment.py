"""Explicit scientific transformation for offline, fixed-grid diagnostics."""

import math
from collections.abc import Iterable, Iterator
from decimal import Decimal
from itertools import groupby

from science.causrca.channels import CHANNELS
from science.causrca.reader import alias, seconds
from science.contracts import Observation

_NUMERIC = frozenset(
    alias(n) for n, t in CHANNELS.items() if t != "Categorical"
)


def _millis(row: Observation) -> int:
    return int(seconds(row.timestamp) * 1000)


def _numeric(value: str) -> str:
    if value in ("True", "False"):
        return "1" if value == "True" else "0"
    if not math.isfinite(float(value)):
        raise ValueError("Non-finite measurement")
    return value


def regularize(
    rows: Iterable[Observation],
    channels: tuple[str, ...],
    step_ms: int = 1000,
    *,
    cutoff: Decimal | None = None,
) -> Iterator[Observation]:
    """Sample held values through the final update or private decision time.

    The latest update at a tied instant wins. No backfill is performed.
    Consumers must exhaust the iterator before accepting the projection.
    """
    if (
        not channels
        or len(set(channels)) != len(channels)
        or not set(channels) <= _NUMERIC
        or type(step_ms) is not int
        or step_ms <= 0
    ):
        raise ValueError("Invalid grid or channels")
    limit = None if cutoff is None else int(seconds(str(cutoff)) * 1000)
    state: dict[str, str] = {}
    index = 0
    count = 0
    previous = -1
    tick = 0
    for instant, events in groupby(rows, _millis):
        if limit is not None and instant > limit:
            raise ValueError("Update after decision")
        if instant <= previous:
            raise ValueError("Clock regression")
        while tick < instant and len(state) == len(channels):
            if count >= 100000:
                raise ValueError("Grid too large")
            yield Observation(
                count,
                str(Decimal(tick) / 1000),
                tuple((name, state[name]) for name in channels),
            )
            tick += step_ms
            count += 1
        for row in events:
            if row.index != index:
                raise ValueError("Recording boundary or missing update")
            index += 1
            for name, value in row.values:
                if value and name in channels:
                    state[name] = _numeric(value)
        previous = instant
        tick = ((instant + step_ms - 1) // step_ms) * step_ms
    if len(state) != len(channels):
        raise ValueError("Missing signal")
    while tick <= (previous if limit is None else limit):
        if count >= 100000:
            raise ValueError("Grid too large")
        yield Observation(
            count,
            str(Decimal(tick) / 1000),
            tuple((name, state[name]) for name in channels),
        )
        tick += step_ms
        count += 1
